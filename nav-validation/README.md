# Route-quality release gate

Before a navigation release ships to the fleet, this gate drives it through
simulated fleet trips on a real OpenStreetMap road network and blocks it if
route quality, ETA accuracy, turn-by-turn guidance or turn legality get worse.
It extends CANVision Fleet (vehicle telemetry over Kafka) from CAN health to
navigation, and reuses the PerfLens noise rule (threshold + 3x MAD).

Results: [results/REPORT.md](results/REPORT.md).

## Pipeline

```
OSM extract ──> road graph ──> router release (A* over node + incoming-way states)
                                  │  routes + turn-by-turn guidance
                                  ▼
simulated day of traffic (seed) ──> simulated drives ──> fleet telemetry (gzipped JSONL:
   speeds, congestion,                                    trip_start with ETA, 1 Hz GPS,
   turn delays                                            instruction, manoeuvre, arrive)
                                                                  │ ingest
                                                                  ▼
                                   SQLite ──SQL──> per-trip metrics ──> gate ──> REPORT.md
```

- **Map** (`graph.py`): drivable OSM ways, one-way rules (incl. roundabouts and
  motorways), maxspeed parsing, and `no_*` / `only_*` turn-restriction relations.
- **Router** (`router.py`): A* over (node, previous node, incoming way) states so
  turn restrictions and U-turn bans can be enforced. The heuristic is
  straight-line distance over the top speed, so it is admissible; a test checks
  A* against Dijkstra on real Monaco trips. Plans with a historical speed model.
- **Guidance** (`guidance.py`): a manoeuvre is a heading change of 30° or more
  at an intersection, measured over 20 m each side. Each is announced 10 s ahead
  at the planned speed (30–400 m). Instructions that would have to be given
  before the previous manoeuvre are chained and tracked separately.
- **World and drives** (`sim.py`): each seed is one day: a daily slowdown,
  per-road congestion around the class average, and turn delays by direction.
  A vehicle follows its route through that day and emits telemetry with GPS
  noise. The oracle route is A* with perfect knowledge of the day.
- **Store and SQL** (`store.py`): telemetry is ingested into SQLite. A SQL view
  joins instruction and manoeuvre events into warning times and trip start and
  arrive events into actual trip times; a window function (`LAG`) checks GPS
  gaps; a paired self-join finds the trips that changed most between releases.
- **Gate** (`gate.py`): per day, each metric becomes one number per release.
  A metric fails if the candidate's median across days is worse than the
  baseline's by more than the threshold **and** 3x the baseline MAD. Turn
  violations and unroutable trips fail on any increase. A change that is past
  the threshold but inside the noise, yet worse on every day, is flagged for
  review without failing. A data-quality check fails the gate if telemetry is
  missing or has GPS gaps.
- **Coverage**: random trips rarely cross the map's 27 turn restrictions, so
  the runner also builds one targeted trip per restriction where a router that
  ignored it would make the banned turn (25 of 27 could be built).

## Releases tested

| Release | Change | Expected |
|---|---|---|
| `v1-baseline` | current release | — |
| `v2-turn-costs` | turn costs by direction instead of a flat 3 s | pass |
| `v3-flat-speed` | **injected bug**: untagged roads assumed 50 km/h | fail on ETA and route quality |
| `v4-guidance-units` | **injected bug**: km/h→m/s applied twice when sizing announcements | fail on late instructions only |
| `v5-no-restrictions` | **injected bug**: turn restrictions dropped | fail on turn violations |

## Run

```bash
pip install -e '.[dev]'
python -m navval run    --releases releases/*.json --seeds 1-5 --drives 200 --out results
python -m navval gate   --db results/nav.db --baseline v1-baseline --candidate v3-flat-speed   # exit 1 = blocked
python -m navval report --db results/nav.db --baseline v1-baseline --out results
pytest
```

The full matrix (5 releases x 5 days x 225 trips) takes about 2 minutes on 2
CPU cores and is deterministic: the same seeds give the same numbers.

## Limitations

The world is simulated and the GPS is synthetic; no real vehicle data is used.
The map is Monaco (small, dense, 2016). The point is the method: paired
releases on identical days, telemetry-only metrics, a noise-aware gate, and
injected bugs that show each check catches what it should.
