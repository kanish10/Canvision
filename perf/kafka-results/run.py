#!/usr/bin/env python3
"""Measure the real bridge -> Kafka -> durable monitor path; never use kfake.

Only the Python standard library is required. See METHOD.md for definitions.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
import uuid


ROOT = Path(__file__).resolve().parents[2]
FIELDS = [
    "source", "broker", "machine", "vehicles", "configured_rate_per_vehicle",
    "requested_duration_seconds", "active_duration_seconds", "duration_seconds",
    "accepted_frames", "delivered_frames", "processed_events",
    "end_to_end_events_per_second", "latency_p50_ns", "latency_p99_ns",
    "kill_to_alert_observed_ns", "failure_probe_warmup_seconds", "max_consumer_lag", "lag_samples",
    "lost_frames", "duplicate_frames", "rejected_frames", "sequence_gaps", "run_id",
]


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def get_json(base: str, endpoint: str, timeout: float = 2.0) -> object:
    with urlopen(base + endpoint, timeout=timeout) as response:
        return json.load(response)


def count(stats: dict, name: str) -> int:
    value = stats.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RuntimeError(f"missing or invalid measured counter {name}: {value!r}")
    return value


def terminate(process: subprocess.Popen, timeout: float = 20.0) -> None:
    if process.poll() is None:
        process.send_signal(signal.SIGTERM)
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


def launch(argv: list[str], path: Path, commands: list[dict]) -> tuple[subprocess.Popen, object]:
    log = path.open("wb")
    commands.append({"argv": argv, "cwd": str(ROOT), "log": str(path)})
    try:
        process = subprocess.Popen(argv, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                   start_new_session=True)
    except BaseException:
        log.close()
        raise
    return process, log


def wait_ready(process: subprocess.Popen, base: str, timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"monitor exited during startup: {process.returncode}")
        try:
            get_json(base, "/healthz", timeout=1.0)
            stats = get_json(base, "/stats")
            if not isinstance(stats, dict):
                raise RuntimeError("/stats must be a JSON object")
            if count(stats, "processed") or count(stats, "received"):
                raise RuntimeError("fresh run already consumed records; isolation failed")
            return stats
        except (HTTPError, URLError, TimeoutError, ConnectionError):
            time.sleep(0.1)
    raise RuntimeError("monitor readiness timed out (broker/group assignment unavailable)")


def measured_percentile(sorted_ns: list[int], numerator: int) -> int:
    """Exact nearest-rank percentile, no histogram interpolation or sampling."""
    return sorted_ns[(numerator * len(sorted_ns) + 99) // 100 - 1]


def producer_totals(manifests: list[dict]) -> dict:
    result = {"accepted": 0, "delivered": 0, "failed": 0, "per_vehicle": {}}
    for manifest in manifests:
        if manifest.get("source") != "mock":
            raise RuntimeError("benchmark requires explicitly labeled mock producers")
        for name in ("accepted", "delivered", "failed"):
            result[name] += count(manifest, name)
        per_vehicle = manifest.get("per_vehicle")
        if not isinstance(per_vehicle, dict):
            raise RuntimeError("producer omitted its per-vehicle delivery manifest")
        for vehicle_id, values in per_vehicle.items():
            if vehicle_id in result["per_vehicle"]:
                raise RuntimeError(f"overlapping producer vehicle IDs: {vehicle_id}")
            for name in ("accepted", "delivered", "failed", "last_sequence"):
                count(values, name)
            result["per_vehicle"][vehicle_id] = values
    return result


def reset_topics(args: argparse.Namespace, folder: Path, commands: list[dict]) -> None:
    """Explicitly destructive operation confined to the selected local Compose broker."""
    if args.brokers not in ("127.0.0.1:19092", "localhost:19092"):
        raise RuntimeError("--reset-topics is supported only with the local Compose broker on port 19092")
    docker_env = os.environ.copy()
    for name in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
        docker_env.pop(name, None)
    prefix = ["docker", "--host", args.docker_host, "compose", "--project-name", args.compose_project,
              "exec", "-T", "redpanda", "rpk", "topic"]
    log_path = folder / "topic-reset.log"
    with log_path.open("w") as log:
        def run(tail: list[str]) -> subprocess.CompletedProcess:
            argv = prefix + tail + ["-X", "brokers=localhost:9092"]
            commands.append({"argv": argv, "cwd": str(ROOT), "log": str(log_path)})
            result = subprocess.run(argv, cwd=ROOT, env=docker_env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, timeout=30)
            log.write("$ " + " ".join(argv) + "\n" + result.stdout + "\n")
            log.flush()
            return result
        deleted = run(["delete", "vehicle.can.frames", "fleet.alerts"])
        if deleted.returncode:
            raise RuntimeError("topic reset failed; initialize both local benchmark topics first")
        for topic, partitions in (("vehicle.can.frames", "12"), ("fleet.alerts", "3")):
            deadline = time.monotonic() + 15
            while True:
                created = run(["create", topic, "-p", partitions, "-r", "1"])
                if not created.returncode:
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"could not recreate benchmark topic {topic}; inspect topic-reset.log")
                time.sleep(0.2)


def run_one(args: argparse.Namespace, vehicles: int, destination: Path) -> dict:
    run_id = f"{vehicles}v-{uuid.uuid4().hex}"
    folder = destination / run_id
    folder.mkdir()
    commands: list[dict] = []
    processes: list[subprocess.Popen] = []
    logs: list[object] = []
    evidence = {
        "source": "mock", "broker": args.broker_label, "machine": args.machine_label,
        "vehicles": vehicles, "configured_rate_per_vehicle": args.rate,
        "requested_duration_seconds": args.seconds, "run_id": run_id,
        "monitor_base_url": args.url, "brokers": args.brokers, "commands": commands,
        "status": "starting",
    }
    try:
        if args.reset_topics:
            reset_topics(args, folder, commands)
        monitor_argv = [str(args.monitor), "--brokers", args.brokers,
                        "--group", f"canvision-bench-{run_id}",
                        "--state-file", str(folder / "monitor.db"),
                        "--address", args.address, "--capture-latencies", "--start-at-end"]
        monitor, log = launch(monitor_argv, folder / "monitor.log", commands)
        processes.append(monitor)
        logs.append(log)
        initial = wait_ready(monitor, args.url, args.startup_timeout)
        write_json(folder / "consumer-initial.json", initial)

        common = [str(args.bridge), "--brokers", args.brokers, "--rate", str(args.rate),
                  "--session-id", run_id]
        fleet_stats_path = folder / "producer-fleet.json"
        victim_stats_path = folder / "producer-victim.json"
        start_wall_ns = time.time_ns()
        start_ns = time.monotonic_ns()
        fleet, log = launch(common + ["--vehicle-id", "fleet", "--vehicles", str(vehicles - 1),
                                      "--stats-file", str(fleet_stats_path)],
                            folder / "bridge-fleet.log", commands)
        processes.append(fleet)
        logs.append(log)
        victim, log = launch(common + ["--vehicle-id", "victim", "--vehicles", "1",
                                       "--stats-file", str(victim_stats_path)],
                             folder / "bridge-victim.log", commands)
        processes.append(victim)
        logs.append(log)
        evidence.update(start_timestamp_ns=start_wall_ns, start_monotonic_ns=start_ns)
        deadline_ns = start_ns + round(args.seconds * 1_000_000_000)
        while time.monotonic_ns() < deadline_ns:
            for process in processes:
                if process.poll() is not None:
                    raise RuntimeError(f"process {process.args[0]} exited early: {process.returncode}")
            remaining = (deadline_ns - time.monotonic_ns()) / 1_000_000_000
            time.sleep(max(0, min(remaining, 0.1)))

        # Record the actual SIGTERM request, not a precomputed intended kill time.
        kill_wall_ns = time.time_ns()
        kill_ns = time.monotonic_ns()
        victim.send_signal(signal.SIGTERM)
        fleet.send_signal(signal.SIGTERM)
        evidence.update(kill_timestamp_ns=kill_wall_ns, kill_monotonic_ns=kill_ns,
                        active_duration_seconds=(kill_ns - start_ns) / 1_000_000_000)

        drained_ns = None
        totals = None
        final_stats = None
        final_alerts = None
        observation_deadline = time.monotonic() + args.drain_timeout
        while time.monotonic() < observation_deadline:
            if monitor.poll() is not None:
                raise RuntimeError(f"monitor exited while draining: {monitor.returncode}")
            for process in (fleet, victim):
                if process.poll() not in (None, 0):
                    raise RuntimeError(f"producer failed: {process.returncode}; inspect its log")
            if totals is None and all(process.poll() == 0 for process in (fleet, victim)):
                manifests = [json.loads(p.read_text()) for p in (fleet_stats_path, victim_stats_path)]
                totals = producer_totals(manifests)
                if len(totals["per_vehicle"]) != vehicles:
                    raise RuntimeError("producer manifests do not contain the requested vehicle count")
            final_stats = get_json(args.url, "/stats")
            if not isinstance(final_stats, dict):
                raise RuntimeError("invalid stats response")
            processed = count(final_stats, "processed")
            if totals is not None:
                if processed > totals["accepted"]:
                    raise RuntimeError("processed exceeds producer accepted count; isolation failed")
                if processed >= totals["delivered"] and drained_ns is None:
                    drained_ns = time.monotonic_ns()
            if totals is not None and drained_ns is not None:
                break
            time.sleep(0.05)

        if totals is None:
            raise RuntimeError("producer termination/flush did not complete before drain deadline")
        if drained_ns is None:
            write_json(folder / "consumer-at-timeout.json", final_stats)
            raise RuntimeError("consumer did not process delivered manifest before drain deadline; no complete benchmark row")
        if not totals["accepted"] or totals["failed"]:
            raise RuntimeError("empty run or producer delivery failures; inspect manifests")

        final_stats = get_json(args.url, "/stats")
        final_alerts = get_json(args.url, "/alerts")
        latencies = get_json(args.url, "/latencies", timeout=30.0)
        vehicles_state = get_json(args.url, "/vehicles")
        write_json(folder / "consumer-final.json", final_stats)
        write_json(folder / "vehicles-final.json", vehicles_state)
        write_json(folder / "alerts-final.json", final_alerts)
        if not isinstance(latencies, list) or any(isinstance(x, bool) or not isinstance(x, int) or x < 0 for x in latencies):
            raise RuntimeError("latencies must be exact nonnegative per-event nanoseconds")
        processed = count(final_stats, "processed")
        if len(latencies) != processed or not latencies:
            raise RuntimeError("raw latency population does not match unique processed count")
        if count(final_stats, "latency_samples") != processed:
            raise RuntimeError("monitor did not retain the complete latency population")
        if count(final_stats, "lag_samples") < 1:
            raise RuntimeError("no successful real-broker lag sample was collected")
        if count(final_stats, "rejected"):
            raise RuntimeError("consumer rejected records; inspect raw evidence")
        streams = final_stats.get("streams")
        if not isinstance(streams, list) or sum(count(s, "processed") for s in streams) != processed:
            raise RuntimeError("per-stream processed counts do not match aggregate")
        stream_map = {s["vehicle_id"]: s for s in streams if s.get("session_id") == run_id}
        if set(stream_map) != set(totals["per_vehicle"]):
            raise RuntimeError("consumer and producer vehicle manifests do not match")
        for vehicle_id, sent in totals["per_vehicle"].items():
            consumed = stream_map[vehicle_id]
            if count(consumed, "processed") != count(sent, "delivered"):
                raise RuntimeError(f"per-vehicle accounting failed for {vehicle_id}")
            if count(consumed, "last_sequence") != count(sent, "last_sequence"):
                raise RuntimeError(f"per-vehicle sequence did not reach producer end for {vehicle_id}")
        if processed != totals["accepted"] or totals["accepted"] != totals["delivered"]:
            raise RuntimeError("read/produce/durable-process conservation failed")
        if count(final_stats, "sequence_gaps"):
            raise RuntimeError("consumer observed sequence gaps; inspect evidence")
        with gzip.open(folder / "latencies.csv.gz", "wt", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(["source", "broker", "machine", "run_id", "produce_to_durable_process_ns"])
            for latency in latencies:
                writer.writerow(["mock", args.broker_label, args.machine_label, run_id, latency])
        sorted_latencies = sorted(latencies)
        duration = (drained_ns - start_ns) / 1_000_000_000
        row = {
            "source": "mock", "broker": args.broker_label, "machine": args.machine_label,
            "vehicles": vehicles, "configured_rate_per_vehicle": args.rate,
            "requested_duration_seconds": args.seconds,
            "active_duration_seconds": (kill_ns - start_ns) / 1_000_000_000,
            "duration_seconds": duration, "accepted_frames": totals["accepted"],
            "delivered_frames": totals["delivered"], "processed_events": processed,
            "end_to_end_events_per_second": processed / duration,
            "latency_p50_ns": measured_percentile(sorted_latencies, 50),
            "latency_p99_ns": measured_percentile(sorted_latencies, 99),
            "kill_to_alert_observed_ns": None,
            "failure_probe_warmup_seconds": None,
            "max_consumer_lag": count(final_stats, "max_consumer_lag"),
            "lag_samples": count(final_stats, "lag_samples"),
            "lost_frames": totals["accepted"] - processed,
            "duplicate_frames": count(final_stats, "duplicates"),
            "rejected_frames": count(final_stats, "rejected"),
            "sequence_gaps": count(final_stats, "sequence_gaps"), "run_id": run_id,
        }
        evidence.update(status="complete", drained_observed_monotonic_ns=drained_ns,
                        result=row)
        return row
    except BaseException as error:
        evidence.update(status="failed", error=f"{type(error).__name__}: {error}")
        raise
    finally:
        for process in reversed(processes):
            terminate(process)
        for log in logs:
            log.close()
        write_json(folder / "run.json", evidence)


def run_failure_probe(args: argparse.Namespace, row: dict, destination: Path) -> dict:
    """Isolated vehicle failure with all other vehicles continuing to report."""
    vehicles = row["vehicles"]
    session_id = row["run_id"] + "-failure-probe"
    folder = destination / row["run_id"] / "failure-probe"
    folder.mkdir()
    processes: list[subprocess.Popen] = []
    logs: list[object] = []
    commands: list[dict] = []
    evidence = {
        "source": "mock", "broker": args.broker_label, "machine": args.machine_label,
        "vehicles": vehicles, "configured_rate_per_vehicle": args.rate,
        "session_id": session_id, "requested_warmup_seconds": args.failure_warmup,
        "method": "separate probe; only victim terminated until its silent alert is observed",
        "commands": commands, "status": "starting",
    }
    try:
        if args.reset_topics:
            reset_topics(args, folder, commands)
        monitor, log = launch(
            [str(args.monitor), "--brokers", args.brokers,
             "--group", f"canvision-bench-{session_id}",
             "--state-file", str(folder / "monitor.db"), "--address", args.address, "--start-at-end"],
            folder / "monitor.log", commands)
        processes.append(monitor)
        logs.append(log)
        write_json(folder / "consumer-initial.json", wait_ready(monitor, args.url, args.startup_timeout))
        common = [str(args.bridge), "--brokers", args.brokers, "--rate", str(args.rate),
                  "--session-id", session_id]
        fleet, log = launch(common + ["--vehicle-id", "fleet", "--vehicles", str(vehicles - 1),
                                      "--stats-file", str(folder / "producer-fleet.json")],
                            folder / "bridge-fleet.log", commands)
        processes.append(fleet)
        logs.append(log)
        victim, log = launch(common + ["--vehicle-id", "victim", "--vehicles", "1",
                                       "--stats-file", str(folder / "producer-victim.json")],
                             folder / "bridge-victim.log", commands)
        processes.append(victim)
        logs.append(log)
        known_deadline = time.monotonic() + args.startup_timeout
        known = None
        while time.monotonic() < known_deadline:
            if any(process.poll() is not None for process in processes):
                raise RuntimeError("probe process exited before all vehicles were observed")
            known = get_json(args.url, "/vehicles")
            if isinstance(known, list) and len(known) == vehicles and any(v.get("vehicle_id") == "victim" for v in known):
                break
            time.sleep(0.05)
        else:
            raise RuntimeError("probe did not observe every configured mock vehicle")
        warmup_start_ns = time.monotonic_ns()
        warmup_deadline_ns = warmup_start_ns + round(args.failure_warmup * 1_000_000_000)
        while time.monotonic_ns() < warmup_deadline_ns:
            if any(process.poll() is not None for process in processes):
                raise RuntimeError("probe process exited during warmup")
            time.sleep(max(0, min(0.1, (warmup_deadline_ns - time.monotonic_ns()) / 1_000_000_000)))
        before = get_json(args.url, "/vehicles")
        write_json(folder / "vehicles-before-kill.json", before)
        before_ids = {v["vehicle_id"]: v for v in before}
        if len(before_ids) != vehicles or "victim" not in before_ids:
            raise RuntimeError("probe vehicle population changed during warmup")
        if any(v.get("status") == "silent" for v in before):
            raise RuntimeError("probe already had a silent vehicle before victim termination")
        before_alerts = get_json(args.url, "/alerts")
        if any(a.get("vehicle_id") == "victim" and a.get("kind") == "silent" for a in before_alerts):
            raise RuntimeError("victim had already emitted a silent alert before termination")
        kill_wall_ns = time.time_ns()
        kill_ns = time.monotonic_ns()
        victim.send_signal(signal.SIGTERM)
        evidence.update(kill_timestamp_ns=kill_wall_ns, kill_monotonic_ns=kill_ns,
                        actual_warmup_seconds=(kill_ns - warmup_start_ns) / 1_000_000_000)
        deadline = time.monotonic() + args.drain_timeout
        observed_ns = None
        alert = None
        alerts = None
        while time.monotonic() < deadline:
            if fleet.poll() is not None or monitor.poll() is not None:
                raise RuntimeError("continuing fleet or monitor stopped before victim alert observation")
            if victim.poll() not in (None, 0):
                raise RuntimeError("victim did not terminate gracefully")
            alerts = get_json(args.url, "/alerts")
            for candidate in alerts:
                if (candidate.get("vehicle_id") == "victim" and candidate.get("kind") == "silent"
                        and candidate.get("created_timestamp_ns", 0) >= kill_wall_ns):
                    observed_ns = time.monotonic_ns()
                    evidence["alert_observed_timestamp_ns"] = time.time_ns()
                    alert = candidate
                    break
            if alert is not None:
                break
            time.sleep(0.05)
        if alert is None:
            raise RuntimeError("isolated victim silent alert was not observed before deadline")
        after = get_json(args.url, "/vehicles")
        after_ids = {v["vehicle_id"]: v for v in after}
        if set(after_ids) != set(before_ids):
            raise RuntimeError("vehicle set changed during isolated failure probe")
        for vehicle_id, prior in before_ids.items():
            if vehicle_id == "victim":
                continue
            current = after_ids[vehicle_id]
            if current["last_sequence"] <= prior["last_sequence"] or current.get("status") == "silent":
                raise RuntimeError(f"other vehicle {vehicle_id} did not continue reporting during victim failure")
        write_json(folder / "vehicles-at-alert.json", after)
        write_json(folder / "alerts-at-observation.json", alerts)
        write_json(folder / "consumer-at-alert.json", get_json(args.url, "/stats"))
        write_json(folder / "victim-silent-alert.json", alert)
        evidence.update(status="complete", alert_observed_monotonic_ns=observed_ns,
                        kill_to_alert_observed_ns=observed_ns - kill_ns)
        return {"kill_to_alert_observed_ns": observed_ns - kill_ns,
                "failure_probe_warmup_seconds": (kill_ns - warmup_start_ns) / 1_000_000_000}
    except BaseException as error:
        evidence.update(status="failed", error=f"{type(error).__name__}: {error}")
        raise
    finally:
        for process in reversed(processes):
            terminate(process)
        for log in logs:
            log.close()
        write_json(folder / "probe.json", evidence)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bridge", type=Path, default=ROOT / "build-kafka/canvision-bridge")
    parser.add_argument("--monitor", type=Path, default=ROOT / "fleet-monitor/fleet-monitor")
    parser.add_argument("--brokers", default="127.0.0.1:19092")
    parser.add_argument("--address", default="127.0.0.1:8090")
    parser.add_argument("--url", default="http://127.0.0.1:8090")
    parser.add_argument("--vehicles", type=int, nargs="+", default=[10, 50, 100])
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--rate", type=int, default=100)
    parser.add_argument("--broker-label", required=True, help="observed broker/version, not a guess")
    parser.add_argument("--machine-label", default=platform.node())
    parser.add_argument("--output", type=Path,
                        default=ROOT / "perf/kafka-results" / time.strftime("run-%Y%m%dT%H%M%SZ", time.gmtime()))
    parser.add_argument("--startup-timeout", type=float, default=45.0)
    parser.add_argument("--drain-timeout", type=float, default=30.0)
    parser.add_argument("--failure-warmup", type=float, default=3.0,
                        help="minimum warmup after all vehicles are known in the separate failure probe")
    parser.add_argument("--reset-topics", action="store_true",
                        help="DELETE and recreate both topics before each run on the local Compose broker")
    parser.add_argument("--compose-project", default="canvision-fleet")
    parser.add_argument("--docker-host", default="unix:///var/run/docker.sock")
    args = parser.parse_args()
    if args.seconds <= 0 or args.rate < 1 or args.failure_warmup <= 0 or any(n < 2 for n in args.vehicles):
        parser.error("seconds/rate must be positive and each fleet must include at least two vehicles")
    args.bridge = args.bridge.resolve()
    args.monitor = args.monitor.resolve()
    args.output = args.output.resolve()
    for binary in (args.bridge, args.monitor):
        if not binary.is_file() or not os.access(binary, os.X_OK):
            parser.error(f"executable missing: {binary}")
    args.output.mkdir(parents=True, exist_ok=False)
    machine = {
        "source": "mock", "broker": args.broker_label, "machine": args.machine_label,
        "uname": list(platform.uname()), "python": sys.version, "argv": sys.argv,
        "binary_sha256": {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in (args.bridge, args.monitor)},
    }
    try:
        machine["git_head"] = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        machine["git_status"] = subprocess.check_output(
            ["git", "status", "--short"], cwd=ROOT, text=True).splitlines()
    except subprocess.SubprocessError:
        pass
    for filename in ("cpu.max", "memory.max"):
        file = Path("/sys/fs/cgroup") / filename
        if file.exists():
            machine[filename] = file.read_text().strip()
    write_json(args.output / "machine.json", machine)
    with (args.output / "measurements.csv").open("x", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=FIELDS)
        writer.writeheader()
        out.flush()
        for vehicles in args.vehicles:
            print(f"Starting real-broker mock run: vehicles={vehicles}, requested_seconds={args.seconds}", flush=True)
            row = run_one(args, vehicles, args.output)
            print(f"Starting separate isolated vehicle-failure probe: vehicles={vehicles}", flush=True)
            row.update(run_failure_probe(args, row, args.output))
            write_json(args.output / row["run_id"] / "summary.json", row)
            writer.writerow(row)
            out.flush()
            print(json.dumps(row, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, OSError, ValueError, KeyboardInterrupt) as error:
        print(f"benchmark failed: {error}; raw evidence is preserved; no fabricated row was written", file=sys.stderr)
        raise SystemExit(1)
