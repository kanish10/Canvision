#!/usr/bin/env python3
"""Recompute completed broker measurements from raw evidence without rerunning load."""

import argparse
import csv
import gzip
import json
import math
from pathlib import Path


def check(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text())


def same_float(actual, expected, label):
    check(math.isclose(float(actual), expected, rel_tol=1e-12, abs_tol=1e-9),
          f"{label}: CSV {actual!r} differs from raw calculation {expected!r}")


def verify_row(row, root, machine, expected_seconds):
    folder = root / row["run_id"]
    run = read_json(folder / "run.json")
    summary = read_json(folder / "summary.json")
    stats = read_json(folder / "consumer-final.json")
    check(run["status"] == "complete", "load run was not complete")
    for name in ("source", "broker", "machine"):
        check(row[name] == machine[name] == run[name] == summary[name],
              f"inconsistent {name} provenance")
    check(row["source"] == "mock", "unexpected source")
    requested = float(row["requested_duration_seconds"])
    if expected_seconds is not None:
        check(requested == expected_seconds, "requested duration differs from expected benchmark duration")
    active = (run["kill_monotonic_ns"] - run["start_monotonic_ns"]) / 1_000_000_000
    duration = (run["drained_observed_monotonic_ns"] - run["start_monotonic_ns"]) / 1_000_000_000
    check(active >= requested and duration >= active, "recorded monotonic measurement window is incomplete")
    same_float(row["active_duration_seconds"], active, "active duration")
    same_float(row["duration_seconds"], duration, "end-to-end duration")

    manifests = [read_json(folder / name) for name in ("producer-fleet.json", "producer-victim.json")]
    sent = {}
    for manifest in manifests:
        check(manifest["source"] == "mock" and manifest["session_id"] == row["run_id"],
              "producer source/session does not match the measured run")
        for name in ("accepted", "delivered", "failed"):
            check(manifest[name] == sum(v[name] for v in manifest["per_vehicle"].values()),
                  f"producer per-vehicle {name} does not sum to its aggregate")
        for vehicle_id, data in manifest["per_vehicle"].items():
            check(vehicle_id not in sent, "producer vehicle IDs overlap")
            sent[vehicle_id] = data
    check(len(sent) == int(row["vehicles"]), "wrong vehicle count in producer manifests")
    accepted = sum(m["accepted"] for m in manifests)
    delivered = sum(m["delivered"] for m in manifests)
    check(accepted == int(row["accepted_frames"]), "CSV accepted count differs from manifests")
    check(delivered == int(row["delivered_frames"]), "CSV delivered count differs from manifests")
    check(all(m["failed"] == 0 for m in manifests), "producer reported failed deliveries")
    check(accepted == delivered == stats["processed"] == int(row["processed_events"]),
          "accepted/delivered/unique processed conservation failed")
    check(stats["received"] == stats["processed"] + stats["duplicates"] + stats["rejected"],
          "consumer received accounting failed")
    streams = {s["vehicle_id"]: s for s in stats["streams"]}
    check(set(streams) == set(sent), "producer and consumer vehicle sets differ")
    for vehicle_id, data in sent.items():
        stream = streams[vehicle_id]
        check(stream["session_id"] == row["run_id"], "consumer stream belongs to another session")
        check(stream["processed"] == data["delivered"] == data["accepted"],
              f"per-vehicle conservation failed: {vehicle_id}")
        check(stream["last_sequence"] == data["last_sequence"] == data["accepted"],
              f"final sequence does not match accepted frame count: {vehicle_id}")
    check(sum(s["processed"] for s in streams.values()) == stats["processed"],
          "per-stream processed counts do not sum to aggregate")
    check(int(row["lost_frames"]) == accepted - stats["processed"] == 0,
          "loss accounting differs from CSV or is nonzero")
    for csv_name, stats_name in (("duplicate_frames", "duplicates"), ("rejected_frames", "rejected"),
                                 ("sequence_gaps", "sequence_gaps"),
                                 ("max_consumer_lag", "max_consumer_lag"), ("lag_samples", "lag_samples")):
        check(int(row[csv_name]) == stats[stats_name], f"{csv_name} differs from consumer evidence")
    check(stats["lag_samples"] > 0 and stats["rejected"] == stats["sequence_gaps"] == 0,
          "lag unavailable, rejected messages or sequence gaps")
    same_float(row["end_to_end_events_per_second"], stats["processed"] / duration, "events/s")

    latencies = []
    with gzip.open(folder / "latencies.csv.gz", "rt", newline="") as handle:
        for sample in csv.DictReader(handle):
            for name in ("source", "broker", "machine", "run_id"):
                check(sample[name] == row[name], f"raw latency {name} provenance differs")
            value = int(sample["produce_to_durable_process_ns"])
            check(value >= 0, "negative raw latency")
            latencies.append(value)
    check(len(latencies) == stats["processed"] == stats["latency_samples"],
          "raw latency count differs from unique processed population")
    latencies.sort()
    for percentile in (50, 99):
        quotient, remainder = divmod(percentile * len(latencies), 100)
        rank = quotient + (remainder != 0)
        check(int(row[f"latency_p{percentile}_ns"]) == latencies[rank - 1],
              f"p{percentile} does not match exact nearest-rank raw observations")

    probe_folder = folder / "failure-probe"
    probe = read_json(probe_folder / "probe.json")
    check(probe["status"] == "complete", "isolated failure probe did not complete")
    check(probe["vehicles"] == int(row["vehicles"]), "failure probe vehicle configuration differs")
    for name in ("source", "broker", "machine"):
        check(probe[name] == row[name], f"failure probe {name} differs")
    killed_to_observed = probe["alert_observed_monotonic_ns"] - probe["kill_monotonic_ns"]
    check(int(row["kill_to_alert_observed_ns"]) == probe["kill_to_alert_observed_ns"] == killed_to_observed,
          "kill-to-alert interval does not match raw monotonic observations")
    check(probe["actual_warmup_seconds"] >= probe["requested_warmup_seconds"],
          "probe warmup did not meet its configured duration")
    same_float(row["failure_probe_warmup_seconds"], probe["actual_warmup_seconds"], "probe warmup")
    before = {v["vehicle_id"]: v for v in read_json(probe_folder / "vehicles-before-kill.json")}
    after = {v["vehicle_id"]: v for v in read_json(probe_folder / "vehicles-at-alert.json")}
    check(set(before) == set(after) and len(before) == int(row["vehicles"]) and "victim" in before,
          "probe vehicle sets differ or victim is missing")
    check(all(v["status"] != "silent" for v in before.values()), "probe vehicle was silent before termination")
    for vehicle_id, previous in before.items():
        if vehicle_id == "victim":
            continue
        check(after[vehicle_id]["last_sequence"] > previous["last_sequence"],
              f"control vehicle did not advance while victim failed: {vehicle_id}")
        check(after[vehicle_id]["status"] != "silent", f"control vehicle became silent: {vehicle_id}")
    alert = read_json(probe_folder / "victim-silent-alert.json")
    check(alert["vehicle_id"] == "victim" and alert["kind"] == "silent", "wrong observed failure alert")
    check(alert["created_timestamp_ns"] >= probe["kill_timestamp_ns"], "victim alert predates termination")
    check(probe["alert_observed_timestamp_ns"] >= alert["created_timestamp_ns"],
          "alert observation predates alert creation")
    for name in row:
        if isinstance(summary.get(name), (int, float)) and not isinstance(summary[name], bool):
            same_float(row[name], summary[name], f"summary {name}")
        else:
            check(row[name] == str(summary.get(name)), f"summary {name} differs from CSV")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="runner output containing measurements.csv and machine.json")
    parser.add_argument("--expected-seconds", type=float, help="reject short smoke checks, for example 60")
    parser.add_argument("--expected-vehicles", type=int, nargs="+", help="require exactly these fleet configurations")
    args = parser.parse_args()
    root = args.directory.resolve()
    with (root / "measurements.csv").open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    check(rows, "no completed measurement rows")
    if args.expected_vehicles is not None:
        check(sorted(int(row["vehicles"]) for row in rows) == sorted(args.expected_vehicles),
              "completed fleet configurations differ from the expected sweep")
    machine = read_json(root / "machine.json")
    check(len({row["run_id"] for row in rows}) == len(rows), "repeated run identity")
    for row in rows:
        verify_row(row, root, machine, args.expected_seconds)
        print(f"PASS: {row['vehicles']} mock vehicles; {row['processed_events']} unique durable events; "
              "raw percentiles, monotonic durations, producer conservation and isolated failure probe verified")
    print(f"PASS: {len(rows)} completed real-broker measurement configurations")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"verification failed: {error}")
