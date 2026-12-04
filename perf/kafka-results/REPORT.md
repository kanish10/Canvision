# Measured Kafka fleet performance

The sweep started 2026-12-04 15:26:34 JST. Every row uses **native mock CAN vehicles**, a **real single-node Redpanda v24.3.1 Docker broker**, and Cloud Linux machine **cdb23a2727d3**. These are not vehicle-hardware or kfake performance results.

Measured implementation commit: `242d971947ea287cca5c76dd2e23c23f3e28acb9`. The working tree was clean at provenance capture. Bridge and monitor ran as native host processes; the broker ran in Docker. Machine: Linux `6.18.64`, `x86_64`; observed cgroup CPU quota `400000 100000` and memory limit `17179869184` bytes. See [`measured/machine.json`](measured/machine.json) for executable SHA-256 hashes and the exact invocation.

The workload capped each mock vehicle at **100 reads/s**. That is an input setting, not a throughput guarantee. Every fleet remained active for the full requested **60 seconds**. The measured processing duration also includes producer startup, final flush and the observed durable consumer drain.

| Source | Broker | Machine | Mock vehicles | Unique processed events | Active duration (s) | Through drain (s) | End-to-end events/s | p50 (ms) | p99 (ms) | Max observed lag (records) | Lost accepted frames | Duplicate frames |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| mock | Redpanda v24.3.1 | cdb23a2727d3 | 10 | 59,758 | 60.000236775 | 60.056369443 | 995.031843 | 9.679328 | 42.867964 | 144 | 0 | 0 |
| mock | Redpanda v24.3.1 | cdb23a2727d3 | 50 | 294,967 | 60.000281336 | 60.071794501 | 4910.241195 | 11.804383 | 113.540228 | 1,057 | 0 | 0 |
| mock | Redpanda v24.3.1 | cdb23a2727d3 | 100 | 568,208 | 60.000068828 | 60.057473810 | 9461.070604 | 15.105716 | 463.750797 | 6,993 | 0 | 0 |

The CSV retains the measured integer-nanosecond percentiles and full floating-point rate values. Displayed rates are rounded. Percentiles use the exact nearest-rank observation from **every unique event**, after the consumer's durable bbolt batch commit. Histogram interpolation and sampling were not used to generate these percentiles.

The accepted producer count, broker-acknowledged delivery count, durable consumer count, every per-vehicle count and final sequence all agree in every load run. Rejected records and sequence gaps were also zero. Loss is defined over accepted bridge events; native mock schedules and the per-vehicle cap do not promise a fixed generated population. These are tested workloads, not a claim of maximum system capacity.

## Isolated vehicle-failure probes

Alert timing uses a **separate probe after each load measurement**, with the same configured fleet size, broker, machine and mock source. After every vehicle was observed and the configured warmup elapsed, the runner sent **SIGTERM only to the victim process**. Every other vehicle continued producing: its sequence advanced and it remained non-silent at alert observation. This avoids changing the full-fleet population during the 60-second throughput run.

| Source | Broker | Machine | Mock vehicles | Actual warmup after all vehicles observed (s) | SIGTERM request to first REST-visible silent alert (s) | Successful lag samples in load run |
|---|---|---|---:|---:|---:|---:|
| mock | Redpanda v24.3.1 | cdb23a2727d3 | 10 | 3.006886493 | 2.027025548 | 602 |
| mock | Redpanda v24.3.1 | cdb23a2727d3 | 50 | 3.014939779 | 2.142840345 | 601 |
| mock | Redpanda v24.3.1 | cdb23a2727d3 | 100 | 3.020261003 | 2.153904069 | 588 |

Alert time includes any in-progress frame, graceful producer flush, monitor evaluation delay, and the REST poll that first observed the alert. It is measured with a monotonic clock, not inferred by adding the silence threshold. It does not claim browser paint latency, alert-topic consumption latency, or SIGKILL crash latency. Alert-topic publication and durable replay are separately covered by kfake integration tests.

Max lag is the largest **successfully observed** sum of broker end offsets minus consumer-group committed offsets. The monitor uses a 100 ms ticker; requests can take time or fail, so the observed maximum is not a bound on unsampled instantaneous lag. Successful sample counts are shown above.

## Exact commands

Broker and topic startup:

```sh
docker --host=unix:///var/run/docker.sock compose up -d redpanda topic-init
```

After stopping the Compose demo bridge, monitor and dashboard, the actual measured invocation was:

```sh
LD_LIBRARY_PATH=/workspace/perf-tools/kafka-root/usr/lib/x86_64-linux-gnu python3 perf/kafka-results/run.py --bridge build-kafka/canvision-bridge --monitor fleet-monitor/fleet-monitor --brokers 127.0.0.1:19092 --vehicles 10 50 100 --seconds 60 --rate 100 --reset-topics --broker-label 'Redpanda v24.3.1 (Docker, single node)' --machine-label cdb23a2727d3 --output perf/kafka-results/measured
python3 perf/kafka-results/verify.py perf/kafka-results/measured --expected-seconds 60 --expected-vehicles 10 50 100
```

`--reset-topics` explicitly deletes the two topics on this dedicated local broker between phases. It must not be used against topic data that should be retained. The verifier recomputed all percentiles, rates, sequence and frame accounting, and continuing control-vehicle traffic from saved evidence; all configurations passed.

## Build, tests and failures

The C++ bridge builds without Qt. The original Qt targets still build. Go race tests and vet, the dashboard build and browser tests, and an actual full Compose REST/WebSocket/alert check passed. See [`VALIDATION.md`](VALIDATION.md) for exact build/test commands and sandbox dependency setup.

Initial ordinary Docker dependency builds failed under the sandbox HTTPS proxy: npm reported `Exit handler never called!`, and Go reported an untrusted certificate. Both images were rebuilt successfully using temporary BuildKit certificate-secret mounts with TLS verification enabled. The shipped Dockerfiles do not contain the session certificate. The real broker ran successfully, and no measured configuration failed.

The pipeline uses one active monitor with its durable state volume retained across restarts; horizontal state migration is not implemented. SocketCAN is supported by the bridge but was not benchmarked in these mock-fleet runs.

## Evidence

- [`measurements.csv`](measurements.csv): copy of the complete CSV with source/broker/machine labels.
- [`measured/measurements.csv`](measured/measurements.csv): original runner output.
- [`measured/machine.json`](measured/machine.json): code revision, binary hashes and machine limits.
- [`measured/runs.log`](measured/runs.log): raw sweep output.
- Each run directory contains accepted/delivered producer manifests, consumer and per-vehicle snapshots, expanded process commands, raw `latencies.csv.gz`, and a separate `failure-probe/` directory with before/after traffic and observed alert timestamps.
- [`measured/verification.log`](measured/verification.log): independent evidence-check output.
- [`METHOD.md`](METHOD.md): precise metric definitions and local reproduction instructions.
