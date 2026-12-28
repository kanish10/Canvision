# Measured CANVision performance

Measured on 2026-12-04 UTC with Release build, Qt 5.15.15 offscreen, and the production reader pthread → bounded queue → GUI-thread database drain. All rows are **mock**, not vehicle or SocketCAN runs. Targets are requested synthetic aggregate rates. Durations and rates below are rounded from the raw CSV.

| Source | Load (target frames/s) | Duration (s) | Processed frames | Measured frames/s | IDs | Queue drops | Socket overruns | Peak queue depth |
|---|---:|---:|---:|---:|---:|---:|---|---:|
| mock | native | 60.003073 | 25,441 | 423.994951 | 12 | 0 | N/A | 30 |
| mock | 1,000 | 60.010284 | 60,005 | 999.911944 | 12 | 0 | N/A | 133 |
| mock | 1,000 | 60.558676 | 60,521 | 999.377863 | 128 | 0 | N/A | 815 |
| mock | 5,000 | 60.008978 | 300,012 | 4999.451921 | 12 | 0 | N/A | 771 |
| mock | 5,000 | 60.201127 | 300,569 | 4992.747089 | 128 | 0 | N/A | 8,192 |
| mock | 10,000 | 60.007003 | 600,012 | 9999.032885 | 12 | 0 | N/A | 1,594 |
| mock | 10,000 | 60.582271 | 605,570 | 9995.828695 | 128 | 0 | N/A | 6,000 |

All seven mock runs had zero blocked pushes and matched reader counts, GUI processed counts, and summed per-ID database counts. The queue retains its blocking behavior, so queue-full waits do not discard frames. Mock input runs in the reader thread and can be backpressured; this does not test kernel packet loss or establish maximum capacity.

Native mock clustering: **12 of 12 signals assigned to 4 nonempty clusters**; C0=1, C1=3, C2=3, C3=5. The real production feature extractor and GUI clustering slot were used (k=4, seed=42). These are partitions, not a measurement of classification accuracy.

Resume wording supported by the mock measurement:

> Benchmarked CANVision at 9,995.83 mock CAN frames/s across 128 arbitration IDs, processing 605,570 frames in 60.582 seconds with zero queue drops; clustered 12 native mock signals into four groups.

The kernel vcan module is unavailable, CAN sockets are unsupported, and interface creation is not permitted. No vcan run succeeded. See `vcan-attempt.log` and `vcan-harness-check.log`.

Evidence: `measurements.csv` (unrounded values), all `mock-*-clusters.csv` files (per-ID frame counts and assignments), `runs.log` (expanded commands and raw output), `environment.txt` (measured code revision and binary hashes), `build.log`, `verification.log`, and `queue-check.log`. Full method, setup and commands: `../README.md`.
