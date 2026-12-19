"""SQLite store for drives and fleet telemetry, and the SQL that turns
telemetry into per-drive quality metrics."""

from __future__ import annotations

import gzip
import json
import sqlite3
from pathlib import Path

SCHEMA = """
PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS releases(
  name TEXT PRIMARY KEY, config_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY, release TEXT NOT NULL REFERENCES releases(name),
  seed INTEGER NOT NULL, drives INTEGER NOT NULL, map TEXT NOT NULL,
  UNIQUE(release, seed));
-- Static facts per drive: the plan, the independent legality check, and the
-- oracle (best legal route time under that day's true conditions).
CREATE TABLE IF NOT EXISTS drives(
  run_id INTEGER NOT NULL REFERENCES runs(id), drive_id INTEGER NOT NULL,
  vehicle TEXT NOT NULL, origin INTEGER NOT NULL, dest INTEGER NOT NULL,
  category TEXT NOT NULL DEFAULT 'random',  -- 'random' trip or targeted 'restriction' scenario
  route_found INTEGER NOT NULL, route_m REAL, oracle_s REAL NOT NULL,
  illegal_manoeuvres INTEGER NOT NULL DEFAULT 0, route_ways TEXT,
  PRIMARY KEY(run_id, drive_id));
CREATE TABLE IF NOT EXISTS events(
  run_id INTEGER NOT NULL, vehicle TEXT NOT NULL, t REAL NOT NULL, type TEXT NOT NULL,
  idx INTEGER, kind TEXT, eta_s REAL, chained INTEGER);
CREATE INDEX IF NOT EXISTS events_key ON events(run_id, vehicle, type, idx);
CREATE TABLE IF NOT EXISTS gps(
  run_id INTEGER NOT NULL, vehicle TEXT NOT NULL, t REAL NOT NULL,
  lat REAL NOT NULL, lon REAL NOT NULL, speed_mps REAL NOT NULL);
CREATE INDEX IF NOT EXISTS gps_key ON gps(run_id, vehicle, t);
"""

# Seconds of warning below which an instruction counts as late.
LATE_LEAD_S = 6.0

DRIVE_METRICS_VIEW = f"""
CREATE VIEW IF NOT EXISTS drive_metrics AS
WITH start AS (
  SELECT run_id, vehicle, t, eta_s FROM events WHERE type = 'trip_start'),
arr AS (
  SELECT run_id, vehicle, t FROM events WHERE type = 'arrive'),
lead AS (
  SELECT i.run_id, i.vehicle, i.chained, m.t - i.t AS lead_s
  FROM events i
  JOIN events m ON m.run_id = i.run_id AND m.vehicle = i.vehicle
               AND m.idx = i.idx AND m.type = 'manoeuvre'
  WHERE i.type = 'instruction'),
lead_by_drive AS (
  SELECT run_id, vehicle, COUNT(*) AS manoeuvres, SUM(chained) AS chained,
         SUM(chained = 0) AS standalone,
         SUM(chained = 0 AND lead_s < {LATE_LEAD_S}) AS late_instructions,
         MIN(CASE WHEN chained = 0 THEN lead_s END) AS min_lead_s
  FROM lead GROUP BY run_id, vehicle)
SELECT d.run_id, d.drive_id, d.vehicle, d.category, d.illegal_manoeuvres, d.route_m,
       arr.t - start.t AS actual_s, start.eta_s AS planned_eta_s, d.oracle_s,
       100.0 * ABS(start.eta_s - (arr.t - start.t)) / (arr.t - start.t) AS eta_abs_err_pct,
       100.0 * ((arr.t - start.t) / d.oracle_s - 1.0) AS regret_pct,
       COALESCE(l.manoeuvres, 0) AS manoeuvres,
       COALESCE(l.chained, 0) AS chained_instructions,
       COALESCE(l.standalone, 0) AS standalone_instructions,
       COALESCE(l.late_instructions, 0) AS late_instructions,
       l.min_lead_s
FROM drives d
JOIN start ON start.run_id = d.run_id AND start.vehicle = d.vehicle
JOIN arr ON arr.run_id = d.run_id AND arr.vehicle = d.vehicle
LEFT JOIN lead_by_drive l ON l.run_id = d.run_id AND l.vehicle = d.vehicle
WHERE d.route_found = 1;
"""

# Telemetry quality: every drive must have start/arrive events and no GPS gap
# longer than 2 s. Uses a window function over each vehicle's fixes.
GPS_GAPS_SQL = """
SELECT run_id, vehicle, COUNT(*) AS fixes, MAX(t - prev_t) AS max_gap_s
FROM (SELECT run_id, vehicle, t,
             LAG(t) OVER (PARTITION BY run_id, vehicle ORDER BY t) AS prev_t
      FROM gps WHERE run_id = ?)
GROUP BY run_id, vehicle
"""

# Paired comparison: the drives whose route quality changed most between two
# runs on the same seed (same day of traffic, same origin/destination).
WORST_DRIVES_SQL = """
SELECT c.drive_id, b.regret_pct AS base_regret, c.regret_pct AS cand_regret,
       c.regret_pct - b.regret_pct AS delta_regret,
       b.eta_abs_err_pct AS base_eta_err, c.eta_abs_err_pct AS cand_eta_err,
       b.actual_s AS base_s, c.actual_s AS cand_s, c.oracle_s,
       b.late_instructions AS base_late, c.late_instructions AS cand_late,
       c.illegal_manoeuvres AS cand_illegal
FROM drive_metrics b
JOIN drive_metrics c ON c.drive_id = b.drive_id
WHERE b.run_id = ? AND c.run_id = ? AND b.category = 'random'
ORDER BY {order} DESC
LIMIT ?
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.executescript(DRIVE_METRICS_VIEW)

    def close(self) -> None:
        self.db.close()

    def put_release(self, name: str, config: dict) -> None:
        self.db.execute("INSERT OR REPLACE INTO releases VALUES (?, ?)", (name, json.dumps(config, sort_keys=True)))

    def new_run(self, release: str, seed: int, drives: int, map_name: str) -> int:
        old = self.db.execute("SELECT id FROM runs WHERE release = ? AND seed = ?", (release, seed)).fetchone()
        if old:
            for table in ("drives", "events", "gps"):
                self.db.execute(f"DELETE FROM {table} WHERE run_id = ?", (old["id"],))
            self.db.execute("DELETE FROM runs WHERE id = ?", (old["id"],))
        cur = self.db.execute(
            "INSERT INTO runs(release, seed, drives, map) VALUES (?, ?, ?, ?)", (release, seed, drives, map_name)
        )
        return int(cur.lastrowid)

    def put_drives(self, run_id: int, rows: list[dict]) -> None:
        self.db.executemany(
            "INSERT INTO drives VALUES (:run_id, :drive_id, :vehicle, :origin, :dest, :category, :route_found,"
            " :route_m, :oracle_s, :illegal_manoeuvres, :route_ways)",
            [dict(r, run_id=run_id) for r in rows],
        )

    def ingest_telemetry(self, run_id: int, path: str | Path) -> int:
        """Load one run's telemetry file (gzipped JSON lines) into SQLite."""
        ev, fixes = [], []
        with gzip.open(path, "rt") as f:
            for line in f:
                rec = json.loads(line)
                if rec["type"] == "gps":
                    fixes.append((run_id, rec["vehicle"], rec["t"], rec["lat"], rec["lon"], rec["speed_mps"]))
                else:
                    ev.append(
                        (
                            run_id,
                            rec["vehicle"],
                            rec["t"],
                            rec["type"],
                            rec.get("idx"),
                            rec.get("kind"),
                            rec.get("eta_s"),
                            rec.get("chained"),
                        )
                    )
        self.db.executemany("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ev)
        self.db.executemany("INSERT INTO gps VALUES (?, ?, ?, ?, ?, ?)", fixes)
        self.db.commit()
        return len(ev) + len(fixes)

    def run_id(self, release: str, seed: int) -> int | None:
        row = self.db.execute("SELECT id FROM runs WHERE release = ? AND seed = ?", (release, seed)).fetchone()
        return None if row is None else int(row["id"])

    def seeds(self, release: str) -> list[int]:
        return [r["seed"] for r in self.db.execute("SELECT seed FROM runs WHERE release = ? ORDER BY seed", (release,))]

    def releases(self) -> list[str]:
        return [r["release"] for r in self.db.execute("SELECT release FROM runs GROUP BY release ORDER BY MIN(id)")]

    def drive_metrics(self, run_id: int) -> list[sqlite3.Row]:
        return list(self.db.execute("SELECT * FROM drive_metrics WHERE run_id = ? ORDER BY drive_id", (run_id,)))

    def unrouted(self, run_id: int) -> int:
        return int(
            self.db.execute("SELECT COUNT(*) FROM drives WHERE run_id = ? AND route_found = 0", (run_id,)).fetchone()[0]
        )

    def gps_gaps(self, run_id: int) -> list[sqlite3.Row]:
        return list(self.db.execute(GPS_GAPS_SQL, (run_id,)))

    def worst_drives(self, base_run: int, cand_run: int, order: str = "delta_regret", limit: int = 5):
        allowed = {"delta_regret", "cand_eta_err - base_eta_err", "cand_late - base_late", "cand_illegal"}
        if order not in allowed:
            raise ValueError(order)
        return list(self.db.execute(WORST_DRIVES_SQL.format(order=order), (base_run, cand_run, limit)))
