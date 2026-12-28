# Headless Kafka bridge

```sh
cmake -S . -B build-kafka -DCMAKE_BUILD_TYPE=Release \
  -DCANVISION_GUI=OFF -DCANVISION_KAFKA=ON
cmake --build build-kafka --target canvision-bridge -j4
./build-kafka/canvision-bridge --brokers localhost:9092 --vehicle-id demo \
  --vehicles 10 --rate 100 --seconds 60 --stats-file bridge-stats.json
```

The Kafka option defaults to OFF. GUI builds remain enabled by default; disabling
`CANVISION_GUI` removes the Qt dependency entirely. Install `librdkafka-dev` and
`pkg-config` before enabling the bridge.

`--rate` is a **per-vehicle read cap**, not a measured throughput promise. Each
mock vehicle owns a native `MockCANInterface` and reader thread. Native mock
signal schedules and payload generation remain in use; the cap cannot increase
their intrinsic generation rate. Late reads do not generate catch-up bursts.
For one vehicle the ID is exactly `--vehicle-id`; multiple mock vehicles use
`PREFIX-1`, `PREFIX-2`, etc. `--interface can0` selects SocketCAN and requires
`--vehicles 1`; open failures exit without a mock fallback.

Records go to `vehicle.can.frames`, keyed by the exact vehicle ID. Payload:

```json
{"vehicle_id":"demo-1","session_id":"unique-producer-boot","sequence":1,"can_id":182,"can_flags":0,"dlc":8,"data":[0,0,0,0,0,0,0,0],"produce_timestamp_ns":0}
```

The JSON above illustrates the schema, not a measured event. Data contains DLC
bytes as integers. `can_id` contains only the arbitration ID; `can_flags` carries
SocketCAN EFF/RTR/ERR bits separately and is zero for ordinary mock frames.
Extended, remote-request and error frames must not be decoded as standard mock
speed signals. Payload bytes on non-data frames have no signal meaning.
The timestamp is the producer's Unix wall-clock nanoseconds,
captured immediately before serialization and Kafka enqueue. End-to-end latency
requires synchronized producer/consumer clocks. The sequence starts at one for
each vehicle/session and advances only after local enqueue succeeds. Supply a
new `--session-id` for every bridge start; the default is a newly generated boot
identifier. Do not reuse a vehicle/session pair after a process restart.

The producer uses `enable.idempotence=true` and `acks=all`; each vehicle has one
reader and its key keeps its records in one partition under a stable partition
count. Do not increase a topic's partition count while relying on this ordering.
Queue-full backpressure retries the same event. Delivery failures or incomplete
flushes produce a nonzero exit status. This is not a durable vehicle-side spool:
SIGKILL or a host crash can lose locally buffered records. SIGINT/SIGTERM stop
readers cooperatively and flush delivery callbacks before writing the final
manifest. `--seconds 0` (default) runs until a signal.

The manifest reports source, configured rate, measured duration, accepted,
delivered, failed, enqueue-error counts, session ID, and per-vehicle accepted /
delivered / failed / last-sequence counters. It is written only at clean process
shutdown; use SIGTERM rather than SIGKILL when you need the manifest to audit a
silence experiment. Broker delivery counts are acknowledgements, not consumer
processing counts.

Identity flags accept printable ASCII (including JSON-escaped quotes and
backslashes), with explicit length limits. The JSON serializer escapes control
characters and the Kafka key remains the original vehicle ID.
