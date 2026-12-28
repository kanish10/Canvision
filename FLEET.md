# Kafka fleet telemetry

The fleet pipeline adds a headless C++ producer, a durable Go consumer, and a
React dashboard. The original Qt application remains available. Kafka support
is opt-in: `CANVISION_KAFKA` defaults to `OFF`.

```mermaid
flowchart LR
  CAN[MockCANInterface or SocketCANInterface] --> Bridge[C++ canvision-bridge]
  Bridge --> Frames[vehicle.can.frames]
  Frames --> Monitor[Go fleet-monitor]
  Monitor --> State[(Durable bbolt state and alert outbox)]
  Monitor --> Alerts[fleet.alerts]
  Monitor --> API[REST, WebSocket, Prometheus]
  API --> Dashboard[React fleet dashboard]
```

## Run the full stack

```sh
docker compose up --build -d
docker compose ps -a
docker compose logs -f bridge fleet-monitor
```

Open `http://localhost:3000` on the machine running Docker. Kafka is exposed at
`localhost:19092`, and the monitor is at `http://localhost:8090`. Docker port
bindings use loopback. The single-node Redpanda setup is a local development
stack, without authentication or replication. Broker and monitor state persist
in named volumes across ordinary restarts.

```sh
curl http://localhost:8090/vehicles
curl http://localhost:8090/alerts
curl http://localhost:8090/stats
curl http://localhost:8090/metrics
docker compose restart fleet-monitor
docker compose down
```

## Build the bridge without Qt

Install CMake, a C++17 compiler, pkg-config, and librdkafka development files.
On Debian/Ubuntu, the dependency is `librdkafka-dev`.

```sh
cmake -S . -B build-kafka -DCMAKE_BUILD_TYPE=Release \
  -DCANVISION_GUI=OFF -DCANVISION_KAFKA=ON
cmake --build build-kafka --parallel
./build-kafka/canvision-bridge --brokers localhost:19092 \
  --vehicle-id mock --vehicles 10 --rate 100
./build-kafka/canvision-bridge --brokers localhost:19092 \
  --vehicle-id vehicle-a --interface can0 --rate 100
```

The values in these commands are **configuration**, not measured capacity.
`--rate` caps reads **per vehicle**; native mock schedules can impose a lower
rate. `--vehicles` creates separate mock interfaces. With a single vehicle,
`--vehicle-id` is used verbatim; with multiple vehicles it is suffixed with the
vehicle index. SocketCAN requires a single vehicle and never silently falls
back to mock mode. See [bridge CLI details](src/bridge/README.md).

The producer uses topic `vehicle.can.frames`, key `vehicle_id`, all-replica
acknowledgements, and librdkafka idempotence. All frames for a vehicle use the
same key and partition. Do not change the topic partition count while a vehicle
stream is active: key-to-partition mapping can change. Each bridge session gets
a unique `session_id`; its per-vehicle sequence starts at one.

```json
{
  "vehicle_id": "vehicle-a",
  "session_id": "unique-bridge-boot-id",
  "sequence": 1,
  "can_id": 182,
  "dlc": 2,
  "data": [39, 16],
  "produce_timestamp_ns": 1
}
```

This example illustrates the schema, not recorded telemetry. The actual
producer supplies a Unix nanosecond timestamp immediately before enqueueing.

## Consumer processing and alerts

The monitor stores vehicle state, per-session sequence watermarks, counters,
alerts, and an alert outbox in bbolt. Kafka offsets are committed only after
the input batch is durably processed. If a process stops after state commit
but before Kafka offset commit, the replayed batch is recognized as duplicates
and does not change vehicle state or create the same alert again.

Alerts are persisted with their outbox entries in the same transaction as the
state change. Kafka delivery is retried until acknowledged. A crash after Kafka
acknowledgement but before outbox removal can repeat an alert message; its
stable `id` supports idempotent downstream handling. The dashboard deduplicates
the feed by this ID. The service is a single active stateful monitor instance;
preserve its state volume when restarting it.

Rules use these configured semantics:

- `silent`: no newly processed frame from a known vehicle for **over two seconds**.
- `rate_drop`: a completed one-second processing window contains **less than
  half** the highest completed-window baseline for that vehicle. Exactly half
  does not trigger it. This uses consumer processing times, so a backlog that
  drains in a burst can affect the observed rate and baseline.
- `out_of_range`: mock speed on arbitration ID `0x0B6`, decoded as unsigned
  big-endian bytes 0–1 divided by 100, exceeds the mock generator's allowed
  range of 0–200. This decoder describes the mock schema, not an arbitrary
  vehicle's CAN database.

Each condition produces one alert while active, and can alert again after
recovery. Rules run during processing and periodic checks. HTTP endpoints return
current durable vehicle state and alert history; WebSocket `/ws` sends an initial
snapshot and subsequent updates. Prometheus `/metrics` includes processed-event
counters, sampled group consumer lag, and latency histograms.

## Tests and measurements

```sh
cd fleet-monitor
go test -race -count=1 -timeout=180s ./...
go vet ./...
cd ../fleet-dashboard
npm ci
npm run build
```

Go tests use franz-go's in-process `kfake` cluster for ordering, duplicate
delivery, restart recovery, and alert outbox behavior. Table-driven tests check
the alert thresholds and recovery boundaries. GitHub Actions runs the Go tests,
headless Kafka bridge build, and dashboard build.

The real-broker benchmark method, commands and source labels are in
[perf/kafka-results/METHOD.md](perf/kafka-results/METHOD.md). Measured results
are in [perf/kafka-results/REPORT.md](perf/kafka-results/REPORT.md). A kfake test
pass is not reported as a real-broker performance result.
