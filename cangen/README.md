# cangen

Controllers in a car talk over CAN, and a DBC file describes what each byte means. `cangen` is a Rust command-line tool, with no dependencies, that treats that file as source code:

| Command | What it does |
|---|---|
| `cangen check` | Finds mistakes: overlapping signals, signals that leave the frame, reused IDs, ranges the bits cannot hold |
| `cangen gen` | Generates a C99 header with one struct and `pack`/`unpack` per message: no tables, heap, or libc calls |
| `cangen diff` | Compares two versions and exits 1 if old software would misread new frames, for use as a CI gate |
| `cangen verify` | Compiles the generated C and compares it with a separate decoder on random frames |
| `cangen decode` | Decodes `ID#HEXBYTES` lines, as printed by `candump -L` |

```bash
cargo run --release -- check canvision.dbc
cargo run --release -- gen canvision.dbc --prefix cv -o generated/canvision_can.h
```

```c
cv_speed m;
cv_speed_unpack(&m, frame.data);
float kmh = cv_speed_vehiclespeed_to_phys(m.vehiclespeed);
```

`canvision.dbc` describes the 12 messages of CANVision's simulated bus. `tests/mock_bus.cpp` reads that bus through the generated header, so the definition cannot drift from the code that sends the frames.

## How the output is tested

Wrong bit math compiles fine and looks plausible, so the output is checked in three ways:

1. **Against a second decoder.** The generator works out shifts and masks per byte (`layout::segments`). The reference codec walks one bit at a time (`layout::bit_positions`). `verify` compiles the C with `-Wall -Wextra -Wconversion -Werror` and the undefined-behaviour sanitizer, then compares both on random frames.
2. **Against cantools**, because the first two share an author. `scripts/compare_cantools.py` decodes the same random frames with both.
3. **By planting bugs.** `scripts/mutation_check.py` puts 8 bugs into the generator, one at a time, and requires `verify` to fail each time.

## Results

`scripts/corpus.sh` runs everything on the 120 DBC files in [opendbc](https://github.com/commaai/opendbc) (commit `6f7861a`), which describe real cars:

| Check | Result |
|---|---|
| Generated C vs. reference decoder | 4,015 messages, 33,180 signals, 803,000 frames: 0 mismatches |
| Reference decoder vs. cantools 46.0.0 | 3,598 messages in 104 files, 1,273,800 values: 0 mismatches |
| Skipped as invalid | 208 messages, mostly overlapping signals in one GM file |

cantools could not load the other 16 files.

Code size of `pack` + `unpack` on a Cortex-M4 (`scripts/code_size.sh`, clang `-Os`), against the C that cantools generates, with cantools' buffer-size checks removed so that only the bit handling is compared:

| opendbc file | cangen | cantools |
|---|---|---|
| `tesla_can` | 9,764 B | 12,660 B |
| `tesla_model3_party` | 4,572 B | 6,030 B |
| `tesla_model3_vehicle` | 3,614 B | 4,510 B |
| `tesla_powertrain` | 1,296 B | 1,676 B |
| **Total** | **19,246 B** | **24,876 B (cangen is 23% smaller)** |

These are compiled sizes. Nothing here has run on a physical microcontroller.

## Limits

- `pack` and `unpack` trust the caller to pass a buffer of `<MESSAGE>_LEN` bytes.
- Nested multiplexing (`m0M`) is reported as an error.
- Checksums and rolling counters are treated as plain signals.
