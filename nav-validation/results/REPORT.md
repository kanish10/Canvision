# Route-quality release gate: results

Map: OpenStreetMap extract `monaco.osm.pbf` (Monaco), 15,714 road nodes, 27,575 directed road segments, 27 turn restrictions.  
Matrix: 5 router releases x 5 seeds (simulated days of traffic) x 225 trips (200 random trips + 25 targeted trips that each approach a turn restriction, covering 25 of 27) = 5,625 simulated drives, 26,486 km, 5,189,002 GPS fixes and 139,830 navigation events, all ingested into SQLite and turned into metrics with SQL.

Every number below comes from `nav.db` built by `python -m navval run`. The world is simulated (see Limitations). v3, v4 and v5 are regressions injected on purpose to test the gate.

## Verdicts

| Release | What changed | Gate | Failing metrics | For review (non-blocking) |
|---|---|---|---|---|
| v1-baseline | Current release: per-class default speeds for untagged roads, turn restrictions enforced, uniform 3 s cost per intersection manoeuvre, manoeuvres announced 10 s ahead. | baseline | | |
| v2-turn-costs | Intended improvement: cost turns by direction (left 8 s, right 4 s, straight 1 s, U-turn 15 s) instead of a flat 3 s. | **PASS** | none | ETA error, median trip; ETA error, 90th pct trip |
| v3-flat-speed | INJECTED REGRESSION: a refactor drops the per-class speed table, so every road without a maxspeed tag is assumed to be 50 km/h. | **FAIL** | ETA error, median trip; ETA error, 90th pct trip; Slower than best route, median trip; Slower than best route, 90th pct trip |  |
| v4-guidance-units | INJECTED REGRESSION: guidance converts km/h to m/s twice when sizing the announcement distance, so instructions come about 3.6x too late. Routes are unchanged. | **FAIL** | Instructions with < 6 s warning |  |
| v5-no-restrictions | INJECTED REGRESSION: the map loader update drops OSM turn-restriction relations, so the router plans turns that are not allowed. | **FAIL** | Turn-restriction violations |  |

## Rule

Each seed is one simulated day of traffic; all releases drive the same trips on the same days. Per seed, each metric is reduced to one number (for example the median ETA error over that day's trips). A metric regresses only if the candidate's median across seeds is worse than the baseline's by more than the relative threshold (5%, or an absolute floor for metrics near zero) **and** by more than 3x the baseline's median absolute deviation across seeds. A change past the threshold but inside the noise, where the candidate was worse on every day, is marked for review without failing the release. Turn-restriction violations and unroutable trips fail on any increase. ETA, route and instruction metrics use the random trips; violations are counted over all trips. An instruction is late if the driver gets less than 6 s of warning; instructions chained onto a manoeuvre less than one announcement distance earlier are counted separately, since the road layout, not guidance, sets their warning time.

## v2-turn-costs vs v1-baseline

| Metric | Baseline median | Baseline MAD | Candidate median | Change | Days worse | Verdict |
|---|---|---|---|---|---|---|
| ETA error, median trip (%) | 6.12 | 0.84 | 7.44 | +1.32 pts | warn |
| ETA error, 90th pct trip (%) | 15.00 | 3.79 | 16.45 | +1.44 pts | warn |
| Slower than best route, median trip (%) | 0.00 | 0.00 | 0.00 | -0.00 pts | ok |
| Slower than best route, 90th pct trip (%) | 2.07 | 0.31 | 1.26 | -0.81 pts | ok |
| Instructions with < 6 s warning (%) | 0.00 | 0.00 | 0.00 | +0.00 pts | ok |
| Turn-restriction violations (count) | 0 | 0 | 0 | +0 | ok |
| Trips with no route (count) | 0 | 0 | 0 | +0 | ok |

## v3-flat-speed vs v1-baseline

| Metric | Baseline median | Baseline MAD | Candidate median | Change | Days worse | Verdict |
|---|---|---|---|---|---|---|
| ETA error, median trip (%) | 6.12 | 0.84 | 32.95 | +26.83 pts | regression |
| ETA error, 90th pct trip (%) | 15.00 | 3.79 | 49.86 | +34.86 pts | regression |
| Slower than best route, median trip (%) | 0.00 | 0.00 | 1.75 | +1.75 pts | regression |
| Slower than best route, 90th pct trip (%) | 2.07 | 0.31 | 17.66 | +15.59 pts | regression |
| Instructions with < 6 s warning (%) | 0.00 | 0.00 | 0.00 | +0.00 pts | ok |
| Turn-restriction violations (count) | 0 | 0 | 0 | +0 | ok |
| Trips with no route (count) | 0 | 0 | 0 | +0 | ok |

Evidence, seed 1: trips whose route quality changed most (same trip, same day).

| Trip | Baseline time (s) | Candidate time (s) | Best possible (s) | Baseline ETA error (%) | Candidate ETA error (%) |
|---|---|---|---|---|---|
| 62 | 343 | 524 | 343 | 2.1 | 41.8 |
| 74 | 1531 | 2121 | 1521 | 1.5 | 43.6 |
| 112 | 936 | 1250 | 936 | 1.8 | 45.2 |
| 129 | 285 | 376 | 285 | 5.8 | 22.8 |
| 4 | 920 | 1208 | 920 | 4.9 | 42.7 |

## v4-guidance-units vs v1-baseline

| Metric | Baseline median | Baseline MAD | Candidate median | Change | Days worse | Verdict |
|---|---|---|---|---|---|---|
| ETA error, median trip (%) | 6.12 | 0.84 | 6.12 | +0.00 pts | ok |
| ETA error, 90th pct trip (%) | 15.00 | 3.79 | 15.00 | +0.00 pts | ok |
| Slower than best route, median trip (%) | 0.00 | 0.00 | 0.00 | +0.00 pts | ok |
| Slower than best route, 90th pct trip (%) | 2.07 | 0.31 | 2.07 | +0.00 pts | ok |
| Instructions with < 6 s warning (%) | 0.00 | 0.00 | 56.91 | +56.91 pts | regression |
| Turn-restriction violations (count) | 0 | 0 | 0 | +0 | ok |
| Trips with no route (count) | 0 | 0 | 0 | +0 | ok |

Evidence, seed 1: routes are identical; 56.8% of 1657 standalone instructions gave under 6 s of warning vs 0.0% for the baseline.

## v5-no-restrictions vs v1-baseline

| Metric | Baseline median | Baseline MAD | Candidate median | Change | Days worse | Verdict |
|---|---|---|---|---|---|---|
| ETA error, median trip (%) | 6.12 | 0.84 | 6.12 | +0.00 pts | ok |
| ETA error, 90th pct trip (%) | 15.00 | 3.79 | 15.00 | +0.00 pts | ok |
| Slower than best route, median trip (%) | 0.00 | 0.00 | 0.00 | -0.00 pts | ok |
| Slower than best route, 90th pct trip (%) | 2.07 | 0.31 | 2.07 | +0.00 pts | ok |
| Instructions with < 6 s warning (%) | 0.00 | 0.00 | 0.00 | +0.00 pts | ok |
| Turn-restriction violations (count) | 0 | 0 | 31 | +31 | regression |
| Trips with no route (count) | 0 | 0 | 0 | +0 | ok |

Evidence, seed 1: 31 trips plan a turn that an OSM restriction forbids.

| Trip | From way | Via node | To way | OSM restriction |
|---|---|---|---|---|
| 36 | 93137566 | 252387589 | 254596486 | only_* to way 157719644 |
| 94 | 254596870 | 258068679 | 33749606 | only_* to way 159170450 |
| 106 | 93137566 | 252387589 | 254596486 | only_* to way 157719644 |
| 109 | 92627402 | 1397731778 | 65562952 | no_* to way 65562952 |
| 151 | 261740027 | 2671854123 | 166399491 | no_* to way 166399491 |

## Plots

![worst route](worst_route.png)

![ETA error](eta_error.png)

![instruction lead](instruction_lead.png)

## Limitations

- The world is simulated: speeds start from OSM posted speeds (or class defaults), then a seeded daily slowdown, per-road congestion and turn delays by direction are applied. No real vehicle data is used. GPS fixes are synthetic (1 Hz, 4 m noise).
- The router plans with a historical speed model; the gap between that model and the simulated day is what ETA error measures. The "best possible" route is A* with perfect knowledge of the day.
- The map is the Monaco extract shipped with OSRM's test data (OpenStreetMap, 2016 snapshot, ODbL). Monaco is small and dense, so trips are short (0.8 to 3.5 km straight-line).
- v3, v4 and v5 are deliberate bugs. The point is to show that the gate catches each one with the right metric and passes the safe change (v2).
