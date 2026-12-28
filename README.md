# CANVision — Real-Time CAN Bus Analyzer

A real-time CAN bus reverse-engineering toolkit built in C++/Qt. CANVision decodes and visualizes automotive CAN signals live, with built-in mock data generation so it runs without any hardware.

![Screenshot](docs/screenshot.png)

---

## Features

- **Live CAN message table** — all IDs with hex data, frequency, count, and custom labels
- **Real-time signal plots** — waveform view with auto-scaling; raw byte or 16-bit decoded mode
- **Automatic signal clustering** — k-means++ algorithm groups signals by behavior (fast/slow/toggle/noise)
- **Cluster scatter plot** — 2D visualization of frequency vs. entropy colored by cluster
- **CAN fuzz testing** — Random, Sequential, Bit-flip, and Boundary fuzz modes with adjustable rate
- **Statistics panel** — aggregate frame counts, messages/sec, uptime, per-cluster summary
- **Mock mode** — 12 realistic simulated signals (no CAN hardware required)
- **SocketCAN support** — connects to real `vcan0`/`can0` interfaces with `--live`

---

## Prerequisites

For the optional headless Kafka bridge, durable Go fleet monitor, React dashboard,
Docker Compose stack, tests, and measured mock-fleet results, see
[Kafka fleet telemetry](FLEET.md). Kafka support is disabled by default; the Qt
build below remains available.

For the navigation release gate (OpenStreetMap routing, simulated fleet drives,
SQL metrics over telemetry, and a noise-aware pass/fail gate that caught three
injected navigation bugs), see [nav-validation](nav-validation/README.md) and its
[results](nav-validation/results/REPORT.md).

For the Rust tool that checks CAN interface definitions and generates embedded C
from them, see [cangen](cangen/README.md).

```bash
# Ubuntu 22.04+ / Debian
sudo apt update
sudo apt install -y cmake build-essential qt6-base-dev

# If Qt6 is unavailable:
sudo apt install -y qtbase5-dev
```

---

## Build

```bash
cd CANVision
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j$(nproc)
```

---

## Usage

### Mock mode (default — no hardware needed)

```bash
./build/CANVision
```

Launches with 12 simulated CAN signals covering vehicle speed, RPM, steering, brakes, throttle, coolant temperature, oil pressure, turn signals, headlights, door status, seatbelt, and OBD diagnostics.

### Live CAN interface

```bash
# Set up a virtual CAN for testing
./scripts/setup_vcan.sh

# Run against real or virtual CAN
sudo ./build/CANVision --live --interface vcan0
sudo ./build/CANVision --live --interface can0
```

---

## Architecture Overview

```
Main Thread (Qt event loop)
  ├── QTimer @ 50ms:
  │     1. Drain ThreadSafeQueue → SignalDatabase
  │     2. Refresh MessageTable, SignalPlot, ClusterView
  │     3. Update status bar
  │
  ├── Reader pthread (raw pthread_create):
  │     └── readFrame() → push to ThreadSafeQueue
  │
  └── Fuzzer pthread (started/stopped by user):
        └── generateFrame() → writeFrame()
```

| Module | Description |
|--------|-------------|
| `core/` | CAN interface abstraction, mock generator, thread-safe queue, signal database |
| `analysis/` | Feature extraction (entropy, variance, change rate) + k-means++ clustering |
| `fuzz/` | CAN fuzzing engine with 4 strategies |
| `gui/` | Qt widgets: message table, signal plot, cluster view, main window |

---

## License

MIT License — see [LICENSE](LICENSE).
