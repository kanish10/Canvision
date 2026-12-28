# CANVision fleet dashboard

React, TypeScript and Vite UI for the connected fleet monitor. It renders only
monitor-supplied telemetry: no generated vehicles, alert messages, or benchmark
figures are included in the app.

The vehicle table shows ID, status, current frames/s, decoded mock speed in km/h,
and last-seen time. Search and status filters operate on the latest snapshot.
The live alert feed deduplicates by alert ID and retains the most recent 500
alerts in browser memory. Its summary count describes that visible window, not
a historical total.

## Local development

Start `fleet-monitor` on port 8090, then:

```sh
cd fleet-dashboard
npm ci
npm run dev -- --host 127.0.0.1
```

Open `http://localhost:5173` when ready. Vite proxies `/api/*` to the corresponding
monitor route at `http://127.0.0.1:8090/*` and `/ws` to its WebSocket endpoint.

```sh
npm run build
npm run preview -- --host 127.0.0.1
```

## Production container

From the repository root:

```sh
docker build -f docker/dashboard.Dockerfile -t canvision-dashboard .
docker compose up --build dashboard
```

Nginx serves the built assets on container port 80. Compose maps this to host
port 3000. API and WebSocket requests proxy to `fleet-monitor:8090`. The proxy
preserves the browser Host header, including its port, for same-origin WebSocket
validation.

## Data and connectivity

- REST initialization/fallback: `GET /api/vehicles`, `GET /api/alerts`.
- WebSocket: `/ws`; messages `{type:"snapshot"|"update", vehicles:[], alerts:[]}`.
- Both update types contain the current vehicle snapshot. Alerts merge by their
  durable ID, avoiding duplicates after reconnect or outbox replay.
- The UI reconnects with bounded exponential backoff. While disconnected, REST
  snapshots are polled and the page clearly labels retained data. An old REST
  response cannot overwrite a newer WebSocket update.
- A successful empty response shows an empty fleet. An unavailable monitor shows
  a loading/disconnected state instead of fabricated zero measurements.

## Browser verification

```sh
npm ci
npx playwright install chromium
npm run test:e2e
```

If Chromium is already installed, the equivalent command is:

```sh
PLAYWRIGHT_CHROMIUM_PATH=/usr/bin/chromium npm run test:e2e
```

The browser tests use explicitly labeled test fixtures. They verify WebSocket
updates, duplicate alert IDs, stale REST responses, filters, disconnection,
mobile overflow, and empty states. Fixture values are not performance results.
