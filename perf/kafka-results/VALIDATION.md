# Build and validation evidence

These are functional checks, not substitutes for the real-broker measurements in
`REPORT.md`. The measured source commit and binary hashes are captured separately
in `measured/machine.json`.

## Native builds and tests

The selected Cloud machine initially lacked the Go programming-language toolchain
and librdkafka development files. Go was downloaded from the official release
metadata, its archive SHA-256 verified, and extracted under
`/workspace/perf-tools/go`. The observed toolchain is Go 1.27.4. Debian snapshot
packages for librdkafka 2.8.0 and its development dependencies were extracted into
`/workspace/perf-tools/kafka-root`; no system package installation was needed.

Exact headless bridge build:

```sh
cd /workspace/CANVision
PKG_CONFIG_SYSROOT_DIR=/workspace/perf-tools/kafka-root \
PKG_CONFIG_PATH=/workspace/perf-tools/kafka-root/usr/lib/x86_64-linux-gnu/pkgconfig \
cmake -S . -B build-kafka --fresh -DCMAKE_BUILD_TYPE=Release \
  -DCANVISION_GUI=OFF -DCANVISION_KAFKA=ON
cmake --build build-kafka --target canvision-bridge -j4
```

The bridge's real-broker smoke checks passed, including SIGTERM flush, JSON
identity escaping, invalid argument rejection, and explicit SocketCAN-open
failure without mock fallback. Both original Qt targets still build. Configuring
with both `CANVISION_GUI=OFF` and `CANVISION_KAFKA=OFF` also succeeds without Qt.

The full Go race test and vet commands passed after the CLI and service were
complete:

```sh
cd /workspace/CANVision/fleet-monitor
PATH=/workspace/perf-tools/go/bin:$PATH go test -race -count=1 -timeout=180s ./...
PATH=/workspace/perf-tools/go/bin:$PATH go vet ./...
PATH=/workspace/perf-tools/go/bin:$PATH go build -trimpath -o fleet-monitor ./cmd/fleet-monitor
```

These include table-driven alert boundaries and recovery, and kfake checks for
keyed vehicle ordering, duplicate delivery, restart before/after offset commit,
and durable alert-outbox delivery. CI runs these tests with the C++ bridge and
dashboard build jobs.

Dashboard build and browser tests passed:

```sh
cd /workspace/CANVision/fleet-dashboard
npm ci
npm run build
PLAYWRIGHT_CHROMIUM_PATH=/usr/bin/chromium npm run test:e2e
```

The browser tests use explicitly labeled fixtures. They verify WebSocket
snapshots/updates, duplicate alert IDs, stale REST response handling, reconnects,
filters, responsive layout, and honest empty states. Their fixture values are
not reported as telemetry measurements.

## Compose integration

The managed Docker endpoint was verified before use. The broker started and both
topics were created successfully with:

```sh
cd /workspace/CANVision
docker --host=unix:///var/run/docker.sock compose up -d redpanda topic-init
docker --host=unix:///var/run/docker.sock compose config --quiet
docker --host=unix:///var/run/docker.sock compose exec -T redpanda redpanda --version
```

The observed broker version was `v24.3.1`, build
`afe1a3f1ffd5ce5005b0828c337fa18b4dc6b922`. The pulled image digest was
`sha256:f2f8bb89f1a0747cc6f86440cb3a0916e981e136e1d72392bab179f73492fb0f`.

After images were built, this full-stack command succeeded:

```sh
docker --host=unix:///var/run/docker.sock compose up -d --no-build bridge fleet-monitor dashboard
```

A headless Chromium check against the actual Nginx dashboard confirmed its REST
proxy, connected WebSocket, each configured Compose mock vehicle, positive
durable processing counters, and no browser page errors. This used real monitor
responses, not browser fixtures. Stopping the bridge then produced persisted
silence alerts for each configured mock vehicle through `/api/alerts`.

The application containers were stopped before performance measurements so they
could not add traffic or CPU load to the sweep:

```sh
docker --host=unix:///var/run/docker.sock compose stop bridge
docker --host=unix:///var/run/docker.sock compose stop fleet-monitor dashboard
```

## Sandbox build failures and recovery

Normal dashboard container dependency installation failed with npm's
`Exit handler never called!` error. A normal Go container dependency download
failed with `x509: certificate signed by unknown authority`. This sandbox routes
HTTPS through its session proxy; inner containers need the corresponding trust
configuration. TLS verification was kept enabled.

The images were built using temporary Dockerfiles outside the repository and
BuildKit secrets. The shipped Dockerfiles retain their ordinary dependency
commands and do not contain the session certificate. For the dashboard, the
temporary Dockerfile replaced its `RUN npm ci` with:

```dockerfile
RUN --mount=type=secret,id=proxy_ca,required=true NODE_EXTRA_CA_CERTS=/run/secrets/proxy_ca NODE_USE_ENV_PROXY=1 npm ci --strict-ssl=true
```

For Go, the temporary Dockerfile replaced its download/build commands with:

```dockerfile
RUN --mount=type=secret,id=ca_bundle,required=true SSL_CERT_FILE=/run/secrets/ca_bundle go mod download
RUN --mount=type=secret,id=ca_bundle,required=true SSL_CERT_FILE=/run/secrets/ca_bundle CGO_ENABLED=0 go build -trimpath -o /fleet-monitor ./cmd/fleet-monitor
```

The actual recovery build commands were:

```sh
docker --host=unix:///var/run/docker.sock build \
  -f /workspace/perf-tools/session-dashboard.Dockerfile \
  --secret "id=proxy_ca,src=$CODEX_PROXY_CERT" -t canvision-fleet-dashboard .
docker --host=unix:///var/run/docker.sock build \
  -f /workspace/perf-tools/session-monitor.Dockerfile \
  --secret id=ca_bundle,src=/etc/ssl/certs/ca-certificates.crt \
  -t canvision-fleet-fleet-monitor fleet-monitor
```

Both builds and the subsequent Compose integration passed. The native benchmark
uses the host-built bridge and monitor, and the real Redpanda broker container.
It does not substitute either a kfake cluster or the dashboard test fixtures.
