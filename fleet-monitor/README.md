# Fleet monitor

A franz-go consumer of `vehicle.can.frames`, with durable local state and a Kafka
alert outbox. This service has no Qt dependency. It is intended to run as one
active monitor with its state volume preserved across restarts.

## Run

```sh
cd fleet-monitor
go test -race ./...
go build -o fleet-monitor ./cmd/fleet-monitor
./fleet-monitor --brokers localhost:19092 --group canvision-fleet \
  --address :8090 --state-file ./fleet.db
```

| Flag | Environment | Default |
|---|---|---|
| `--brokers` | `BROKERS` | `localhost:9092` |
| `--group` | `CONSUMER_GROUP` | `canvision-fleet` |
| `--address` | `HTTP_ADDR` | `:8090` |
| `--state-file` | `STATE_FILE` | `fleet.db` |
| `--capture-latencies` | `CAPTURE_LATENCIES` | `false` |
| `--start-at-end` | — | `false` |

A new consumer group starts at the earliest retained records by default. Existing
committed offsets always resume. Explicit `--start-at-end` applies only when there
is no committed offset. Initial reset positions are resolved to concrete broker
offsets before `/healthz` returns success, avoiding a race between readiness and
starting the bridge. Topics must already exist.

## Record and persistence contract

Input JSON fields are `vehicle_id`, `session_id`, `sequence`, `can_id`, `dlc`,
`data` (an integer array), `produce_timestamp_ns`, and optional `can_flags`.
The Kafka key must equal `vehicle_id`. Sequence numbers start at one and increase
within each vehicle/session stream. A bridge must preserve per-stream order and
use a new session ID after losing its sequence state. The service validates
DLC/data lengths, byte ranges, arbitration ID range, and required identity fields.
Malformed records are counted as rejected and their offsets are committed so a
poison record cannot stop the group; they do not mutate vehicle state.

Each bounded Kafka poll is processed in one fsynced bbolt transaction, including
vehicle state, per-stream sequence high-water marks, counters, alerts, and pending
alert messages. Kafka offsets are synchronously committed **after** that transaction
succeeds. The consumer blocks rebalances between poll and commit. A crash after the
database commit but before offset commit replays the batch, whose sequences are
suppressed idempotently. Duplicate records do not refresh last-seen timestamps,
inflate frame rates, or recreate alerts. The accounting identity is
`received = processed + duplicates + rejected`.

Per-stream high-water marks assume the producer ordering contract. Receiving a
higher sequence records any sequence gaps; a later sequence at or below the
high-water mark is suppressed. This is not a reorder buffer. Kafka must retain
its partition count for an active producer stream, because changing a keyed
partition mapping can break that ordering contract.

Alerts are committed with state and asynchronously published to `fleet.alerts`,
keyed by vehicle ID. Failed sends remain in the durable outbox and retry. A crash
after a broker acknowledgment but before removing the outbox entry can redeliver
an alert; its stable `id` lets downstream consumers suppress duplicates. REST and
WebSocket alerts are unique durable records regardless of outbox redelivery.

The state file must accompany the consumer group across restarts. Do not run
multiple active processes against the same bbolt file. Horizontal consumers with
separate databases would require ownership-aware state migration/shared storage;
this demo does not implement that. Stream identities and alert history are retained
on disk without automatic deletion so restart idempotency is preserved; retention
and archival are deployment responsibilities.

## Alert rules

- `silent`: no new unique frame has been processed for strictly more than two
  seconds. A duplicate does not reset this timer. Any new unique frame recovers it.
- `rate_drop`: a completed wall-clock-aligned one-second window has fewer than
  half the highest previously observed completed window's frames. Exactly half
  does not trigger. A startup partial window may establish the first baseline;
  subsequent completed windows can raise it. Returning to at least half clears
  the active condition. Empty windows are evaluated even if no records arrive.
- `out_of_range`: an unflagged standard mock speed frame (`can_id=0xb6`, at least
  two bytes) decodes above the allowed inclusive range zero through 200. Decoding
  uses bytes zero and one as unsigned big-endian, divided by 100. The next valid
  speed frame recovers it. Extended, RTR and error frames are not mock speed data.

A rule emits one alert while its condition stays active, and may emit another
following recovery. The timer runs every 100 milliseconds. Other mock signal
formats are stored as raw telemetry and do not have invented decoding rules.

## HTTP and WebSocket API

- `GET /healthz`: success only once the consumer has joined and resolved its input
  positions; otherwise HTTP 503. It is assignment readiness, not a promise that a
  future broker failure cannot occur.
- `GET /vehicles`: array of `{vehicle_id, session_id, last_sequence,
  last_seen_timestamp_ns, frames_per_second, baseline_frames_per_second, speed,
  status}`. Speed is null until observed; status is `healthy`, `warning` or `silent`.
- `GET /alerts`: durable array of `{id, vehicle_id, kind, message,
  created_timestamp_ns, trigger_timestamp_ns, last_seen_timestamp_ns}`, newest first.
- `GET /ws`: same-origin WebSocket; first message has `type: "snapshot"`, then
  `type: "update"` with the full current `vehicles` and `alerts` arrays. Server ping
  and read/write deadlines clean up dead clients. A reverse proxy must preserve
  the incoming Host header for browser same-origin validation.
- `GET /stats`: durable input counters, current/maximum observed group consumer
  lag, successful lag sample count, raw latency sample count, and per-stream
  processed counts/last sequences. Maximum lag is sampled, not an inferred bound
  between observations.
- `GET /latencies`: exact signed nanosecond samples when `--capture-latencies`
  is enabled. The default response is an empty array because normal daemon mode
  does not retain an unbounded in-memory sample history. Enable capture only for
  a bounded benchmark; every unique event receives one retained sample.
- `GET /metrics`: Prometheus exposition.

All JSON endpoints return arrays rather than null for empty collections.
Nanosecond timestamps are JSON integers; JavaScript clients should use them for
presentation rather than claiming nanosecond precision after Number conversion.

## Metrics and measurement definitions

`fleet_events_total` counts durably processed unique records; use
`rate(fleet_events_total[1m])` for events/s. Duplicate and rejected records have
separate counters. `fleet_consumer_lag` sums positive broker end offsets minus
broker-committed group offsets, sampled every 100 milliseconds. Before a partition's
first commit it uses the concrete initial assigned offset. `fleet_max_consumer_lag`
is the largest successful observed sum in this process; failed admin requests are
not counted as zero samples.

`fleet_event_latency_seconds` is a histogram from the bridge's wall-clock produce
timestamp to the instant **after the durable batch transaction commits**. It does
not stop timing before disk work. All records in a batch share that post-commit
instant. Exact raw observations for benchmark nearest-rank percentiles are exposed
separately; histogram quantile estimates are not used as measured exact percentiles.
Bridge and consumer wall clocks must share a time base. Negative samples are kept
as observed clock skew instead of silently clamping or fabricating latency.

`fleet_alert_latency_seconds` measures durable alert creation after the rule's
trigger: last-seen plus two seconds for silence, the completed window boundary for
rate drops, and the produce timestamp for out-of-range frames. This differs from
the benchmark's directly observed process-kill-to-REST-alert time, and does not
claim to measure browser rendering or alert-topic consumption latency.
