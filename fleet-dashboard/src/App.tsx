import { useEffect, useMemo, useState } from 'react';

type Vehicle = {
  vehicle_id: string;
  session_id: string;
  last_sequence: number;
  last_seen_timestamp_ns: number;
  frames_per_second: number;
  baseline_frames_per_second: number;
  speed: number | null;
  status: 'healthy' | 'warning' | 'silent';
};
type Alert = {
  id: string;
  vehicle_id: string;
  kind: 'silent' | 'rate_drop' | 'out_of_range';
  message: string;
  created_timestamp_ns: number;
  trigger_timestamp_ns: number;
  last_seen_timestamp_ns: number;
};
type Snapshot = { vehicles: Vehicle[]; alerts: Alert[] };
type Connection = 'connecting' | 'live' | 'reconnecting';

const number = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 });
const alertLabels: Record<Alert['kind'], string> = {
  silent: 'Vehicle silent', rate_drop: 'Frame rate dropped', out_of_range: 'Signal out of range',
};

function mergeAlerts(previous: Alert[], incoming: Alert[]) {
  const unique = new Map(previous.map((alert) => [alert.id, alert]));
  incoming.forEach((alert) => unique.set(alert.id, alert));
  return [...unique.values()]
    .sort((a, b) => b.created_timestamp_ns - a.created_timestamp_ns || a.id.localeCompare(b.id))
    .slice(0, 500);
}

function useFleet() {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [connection, setConnection] = useState<Connection>('connecting');
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let disposed = false;
    let socket: WebSocket | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let retryMs = 1000;
    let websocketRevision = 0;
    const controller = new AbortController();
    const apply = (vehicles: unknown, alerts: unknown) => {
      if (disposed || !Array.isArray(vehicles) || !Array.isArray(alerts)) return;
      setSnapshot((previous) => ({
        vehicles: vehicles as Vehicle[],
        alerts: mergeAlerts(previous?.alerts ?? [], alerts as Alert[]),
      }));
      setUpdatedAt(new Date());
      setError('');
    };
    const fetchSnapshot = async () => {
      // A REST request begun before a WS update must not overwrite newer state.
      const revision = websocketRevision;
      try {
        const responses = await Promise.all([
          fetch('/api/vehicles', { signal: controller.signal }),
          fetch('/api/alerts', { signal: controller.signal }),
        ]);
        if (responses.some((response) => !response.ok)) throw new Error('Monitor unavailable');
        const [vehicles, alerts] = await Promise.all(responses.map((response) => response.json()));
        if (websocketRevision === revision) apply(vehicles, alerts);
      } catch {
        if (!disposed && socket?.readyState !== WebSocket.OPEN)
          setError('The monitor is unavailable. Retrying automatically.');
      }
    };
    const connect = () => {
      if (disposed) return;
      socket = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/ws`);
      socket.onopen = () => {
        if (disposed) return;
        retryMs = 1000;
        setConnection('live');
        setError('');
      };
      socket.onmessage = (event) => {
        try {
          const message = JSON.parse(event.data);
          if (message.type === 'snapshot' || message.type === 'update') {
            websocketRevision++;
            apply(message.vehicles, message.alerts);
          }
        } catch {
          if (!disposed) setError('An unreadable update was received. Waiting for the next snapshot.');
        }
      };
      socket.onerror = () => socket?.close();
      socket.onclose = () => {
        if (disposed) return;
        setConnection('reconnecting');
        void fetchSnapshot();
        retry = setTimeout(connect, retryMs);
        retryMs = Math.min(retryMs * 2, 15000);
      };
    };
    void fetchSnapshot();
    connect();
    const poll = setInterval(() => {
      if (socket?.readyState !== WebSocket.OPEN) void fetchSnapshot();
    }, 5000);
    return () => {
      disposed = true;
      controller.abort();
      clearTimeout(retry);
      clearInterval(poll);
      socket?.close();
    };
  }, []);
  return { snapshot, connection, updatedAt, error };
}

function Icon({ name }: { name: 'truck' | 'pulse' | 'alert' | 'search' | 'arrow' }) {
  const paths = {
    truck: <><path d="M3 5h11v12H3zM14 9h4l3 4v4h-7" /><circle cx="7" cy="18" r="2" /><circle cx="18" cy="18" r="2" /></>,
    pulse: <path d="M2 12h5l3-8 4 16 3-8h5" />,
    alert: <><path d="m12 3 10 18H2zM12 9v5" /><path d="M12 17h.01" /></>,
    search: <><circle cx="10" cy="10" r="6" /><path d="m15 15 6 6" /></>,
    arrow: <path d="M5 12h14m-6-6 6 6-6 6" />,
  };
  return <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">{paths[name]}</svg>;
}

function since(timestampNs: number, now: number) {
  const seconds = Math.max(0, Math.floor((now - timestampNs / 1e6) / 1000));
  if (seconds < 1) return 'Just now';
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  return new Date(timestampNs / 1e6).toLocaleString();
}

export default function App() {
  const { snapshot, connection, updatedAt, error } = useFleet();
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const vehicles = snapshot?.vehicles ?? [];
  const alerts = snapshot?.alerts ?? [];
  const healthy = vehicles.filter((vehicle) => vehicle.status === 'healthy').length;
  const warning = vehicles.filter((vehicle) => vehicle.status === 'warning').length;
  const silent = vehicles.filter((vehicle) => vehicle.status === 'silent').length;
  const throughput = vehicles.reduce((sum, vehicle) => sum + vehicle.frames_per_second, 0);
  const filtered = useMemo(() => vehicles
    .filter((vehicle) => vehicle.vehicle_id.toLowerCase().includes(search.toLowerCase()))
    .filter((vehicle) => statusFilter === 'all' || vehicle.status === statusFilter)
    .sort((a, b) => a.vehicle_id.localeCompare(b.vehicle_id, undefined, { numeric: true })),
  [vehicles, search, statusFilter]);
  const value = (n: number) => snapshot ? number.format(n) : '—';

  return <div className="app-shell">
    <aside className="rail" aria-label="Product navigation">
      <a className="brand" href="#overview" aria-label="CANVision fleet overview"><span className="brand-mark">C<span>V</span></span><span>CAN<span className="brand-light">Vision</span><small>FLEET TELEMETRY</small></span></a>
      <div className="rail-label">WORKSPACE</div>
      <a href="#overview" className="nav-link selected" aria-current="page"><Icon name="truck" /> Fleet overview <span className="nav-dot" /></a>
      <a href="#live-alerts" className="nav-link"><Icon name="alert" /> Live alerts</a>
      <div className="rail-bottom"><span className="rail-line" />CANVision<span className="rail-note">Vehicle intelligence, connected.</span></div>
    </aside>

    <div className="main-shell" id="overview">
      <header className="topbar"><div className="breadcrumb">Workspace <span>/</span> <strong>Fleet overview</strong></div><div className={`stream-state ${connection}`} role="status"><span className="status-dot" />{connection === 'live' ? 'Live stream connected' : connection === 'connecting' ? 'Connecting to monitor' : 'Reconnecting to monitor'}</div></header>
      <main>
        <div className="page-heading"><div><div className="eyebrow">CONNECTED VEHICLE OPERATIONS</div><h1>Fleet overview<span>.</span></h1><p>Your fleet’s signals, health, and alerts in one place.</p></div><div className="update-time"><span className="small-label">LAST UPDATED</span><span>{updatedAt ? updatedAt.toLocaleTimeString() : 'Waiting for telemetry'}</span></div></div>
        {error && <div className="notice" role="status"><Icon name="alert" />{error}{snapshot && ' Showing the last received data.'}</div>}
        {connection === 'reconnecting' && !error && <div className="notice" role="status">Live updates are interrupted. Showing the last received data while reconnecting.</div>}

        <section className="stats-grid" aria-label="Fleet summary">
          <article className="stat-card"><div className="stat-title">Vehicles observed <span className="stat-icon"><Icon name="truck" /></span></div><div className="stat-value">{value(vehicles.length)}</div><div className="stat-caption">Unique vehicle identifiers</div></article>
          <article className="stat-card"><div className="stat-title">Healthy vehicles <span className="stat-icon green"><Icon name="pulse" /></span></div><div className="stat-value">{value(healthy)}<span className="value-unit">{snapshot ? ` / ${number.format(vehicles.length)}` : ''}</span></div><div className="stat-caption"><span className="legend-dot green" /> Reporting without an active condition</div></article>
          <article className="stat-card"><div className="stat-title">Fleet throughput <span className="stat-icon purple"><Icon name="pulse" /></span></div><div className="stat-value">{value(throughput)}<span className="value-unit"> frames/s</span></div><div className="stat-caption">Sum of current vehicle frame rates</div></article>
          <article className="stat-card"><div className="stat-title">Recent alerts <span className="stat-icon amber"><Icon name="alert" /></span></div><div className="stat-value">{value(alerts.length)}</div><a className="stat-caption stat-link" href="#live-alerts">View live alert feed <Icon name="arrow" /></a></article>
        </section>

        <div className="content-grid">
          <section className="panel vehicles-panel" aria-labelledby="vehicles-title">
            <div className="panel-heading"><div><h2 id="vehicles-title">Vehicle activity <span className="count-tag">{snapshot ? vehicles.length : '—'}</span></h2><p>Live telemetry from your connected fleet</p></div><span className="live-label"><span className={`status-dot ${connection === 'live' ? 'green' : ''}`} />{connection === 'live' ? 'LIVE' : 'WAITING'}</span></div>
            <div className="table-controls"><label className="search"><Icon name="search" /><span className="sr-only">Search vehicle ID</span><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search vehicle ID…" /></label><label className="status-filter"><span className="sr-only">Filter by vehicle status</span><select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}><option value="all">All statuses</option><option value="healthy">Healthy</option><option value="warning">Warning</option><option value="silent">Silent</option></select></label></div>
            <div className="table-scroll"><table><thead><tr><th scope="col">VEHICLE ID</th><th scope="col">STATUS</th><th scope="col" className="numeric">FRAMES / S</th><th scope="col" className="numeric">SPEED</th><th scope="col">LAST SEEN</th></tr></thead><tbody>
              {filtered.map((vehicle) => <tr key={vehicle.vehicle_id}><th scope="row"><span className="vehicle-name"><span className="vehicle-icon"><Icon name="truck" /></span><span>{vehicle.vehicle_id}<small>Seq. {number.format(vehicle.last_sequence)}</small></span></span></th><td><span className={`badge ${vehicle.status}`}><span className="status-dot" />{vehicle.status}</span></td><td className="numeric mono">{number.format(vehicle.frames_per_second)}</td><td className="numeric mono">{vehicle.speed == null ? '—' : <>{number.format(vehicle.speed)}<span className="speed-unit"> km/h</span></>}</td><td className="last-seen" title={new Date(vehicle.last_seen_timestamp_ns / 1e6).toLocaleString()}>{since(vehicle.last_seen_timestamp_ns, now)}</td></tr>)}
            </tbody></table></div>
            {!snapshot && <div className="empty-state"><span className="empty-icon"><Icon name="pulse" /></span><h3>Waiting for fleet telemetry</h3><p>Vehicle activity will appear when the monitor receives frames.</p></div>}
            {snapshot && filtered.length === 0 && <div className="empty-state"><span className="empty-icon"><Icon name="truck" /></span><h3>{vehicles.length ? 'No matching vehicles' : 'No vehicles observed yet'}</h3><p>{vehicles.length ? 'Try a different identifier or status filter.' : 'Start a bridge to begin streaming vehicle frames.'}</p></div>}
            <div className="table-footer"><span>{snapshot ? `${filtered.length} of ${vehicles.length} vehicles` : 'Awaiting monitor snapshot'}</span><span className="legend"><span><i className="legend-dot green" />{value(healthy)} healthy</span><span><i className="legend-dot amber" />{value(warning)} warning</span><span><i className="legend-dot red" />{value(silent)} silent</span></span></div>
          </section>

          <section className="panel alerts-panel" id="live-alerts" aria-labelledby="alerts-title"><div className="panel-heading"><div><h2 id="alerts-title">Live alerts</h2><p>Latest conditions across your fleet</p></div><span className="alert-ring"><Icon name="alert" /></span></div>
            <div className="alert-feed" aria-label="Recent fleet alerts">
              {alerts.map((alert) => <article className={`alert-item ${alert.kind}`} key={alert.id}><span className="alert-symbol"><Icon name={alert.kind === 'rate_drop' ? 'pulse' : 'alert'} /></span><div className="alert-copy"><div className="alert-line"><h3>{alertLabels[alert.kind] ?? alert.kind}</h3><time dateTime={new Date(alert.created_timestamp_ns / 1e6).toISOString()}>{since(alert.created_timestamp_ns, now)}</time></div><span className="alert-vehicle">{alert.vehicle_id}</span><p>{alert.message}</p></div></article>)}
              {alerts.length === 0 && <div className="empty-state alerts-empty"><span className="empty-icon"><Icon name="pulse" /></span><h3>{snapshot ? 'No alerts received' : 'Waiting for alerts'}</h3><p>{snapshot ? 'Silent vehicles, frame-rate drops, and out-of-range signals appear here.' : 'Connect to the monitor to see fleet conditions.'}</p></div>}
            </div><div className="alerts-footer">Most recent alerts · deduplicated by alert ID</div>
          </section>
        </div>
        <footer className="page-footer"><span><span className="footer-mark">CV</span> CANVision Fleet</span><span>{connection === 'live' ? 'Receiving live monitor snapshots' : 'Automatic reconnection enabled'}</span></footer>
      </main>
    </div>
  </div>;
}
