"""Release gate: compare a candidate router release with the baseline.

Per seed (one simulated day) each release gets one value per metric, e.g. the
median ETA error over all drives that day. The baseline's spread across seeds
is the noise floor. A metric regresses only if the candidate is worse than the
baseline median by BOTH the relative threshold (or an absolute floor, for
metrics near zero) AND three times the baseline's median absolute deviation.
Zero-tolerance metrics (illegal manoeuvres, unroutable trips) fail on any
increase. This is the same rule PerfLens uses for GPU kernels.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

from .store import Store


@dataclass(frozen=True)
class MetricSpec:
    name: str
    label: str
    unit: str
    rel_threshold: float = 0.05
    abs_floor: float = 0.0
    zero_tolerance: bool = False


METRICS = [
    MetricSpec("eta_err_p50", "ETA error, median trip", "%", 0.05, 0.5),
    MetricSpec("eta_err_p90", "ETA error, 90th pct trip", "%", 0.05, 1.0),
    MetricSpec("regret_p50", "Slower than best route, median trip", "%", 0.05, 0.5),
    MetricSpec("regret_p90", "Slower than best route, 90th pct trip", "%", 0.05, 1.0),
    MetricSpec("late_rate", "Instructions with < 6 s warning", "%", 0.05, 1.0),
    MetricSpec("illegal", "Turn-restriction violations", "count", zero_tolerance=True),
    MetricSpec("unrouted", "Trips with no route", "count", zero_tolerance=True),
]


def pct(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    k = (len(s) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def run_summary(store: Store, run_id: int) -> dict[str, float]:
    all_rows = store.drive_metrics(run_id)
    # Quality metrics use the random trips; legality uses every trip, including
    # the targeted turn-restriction scenarios.
    rows = [r for r in all_rows if r["category"] == "random"]
    eta = [r["eta_abs_err_pct"] for r in rows]
    regret = [r["regret_pct"] for r in rows]
    manoeuvres = sum(r["manoeuvres"] for r in rows)
    standalone = sum(r["standalone_instructions"] for r in rows)
    late = sum(r["late_instructions"] for r in rows)
    return {
        "drives": len(rows),
        "scenario_drives": len(all_rows) - len(rows),
        "eta_err_p50": pct(eta, 0.5),
        "eta_err_p90": pct(eta, 0.9),
        "regret_p50": pct(regret, 0.5),
        "regret_p90": pct(regret, 0.9),
        "late_rate": 100.0 * late / standalone if standalone else 0.0,
        "illegal": float(sum(r["illegal_manoeuvres"] for r in all_rows)),
        "unrouted": float(store.unrouted(run_id)),
        "manoeuvres": float(manoeuvres),
        "standalone": float(standalone),
    }


def mad(values: list[float]) -> float:
    m = statistics.median(values)
    return statistics.median(abs(v - m) for v in values)


@dataclass
class MetricVerdict:
    spec: MetricSpec
    base_median: float
    base_mad: float
    cand_median: float
    delta: float
    verdict: str  # "regression", "improvement", "warn", "ok"
    worse_seeds: int = 0  # seeds (days) on which the candidate was worse, paired
    n_seeds: int = 0

    @property
    def delta_pct(self) -> float:
        if self.base_median == 0:
            return float("inf") if self.delta > 0 else 0.0
        return 100.0 * self.delta / abs(self.base_median)


def judge(spec: MetricSpec, base: list[float], cand: list[float]) -> MetricVerdict:
    """base[i] and cand[i] must come from the same seed (same simulated day).

    "warn" is non-blocking: the change is bigger than the threshold but inside
    the baseline's day-to-day noise, yet the candidate was worse on every day.
    It goes to a human for review instead of failing the release.
    """
    bm, cm = statistics.median(base), statistics.median(cand)
    noise = 3.0 * mad(base)
    delta = cm - bm
    worse = sum(c > b for b, c in zip(base, cand, strict=True))
    n = len(base)
    if spec.zero_tolerance:
        verdict = "regression" if delta > 0 else "improvement" if delta < 0 else "ok"
        return MetricVerdict(spec, bm, mad(base), cm, delta, verdict, worse, n)
    step = max(spec.rel_threshold * abs(bm), spec.abs_floor)
    if delta > step and delta > noise:
        verdict = "regression"
    elif -delta > step and -delta > noise:
        verdict = "improvement"
    elif delta > step and n >= 3 and worse == n:
        verdict = "warn"
    else:
        verdict = "ok"
    return MetricVerdict(spec, bm, mad(base), cm, delta, verdict, worse, n)


@dataclass
class GateResult:
    baseline: str
    candidate: str
    seeds: list[int]
    verdicts: list[MetricVerdict]
    data_quality: list[str]

    @property
    def passed(self) -> bool:
        return not self.data_quality and all(v.verdict != "regression" for v in self.verdicts)

    @property
    def regressions(self) -> list[MetricVerdict]:
        return [v for v in self.verdicts if v.verdict == "regression"]

    @property
    def warnings(self) -> list[MetricVerdict]:
        return [v for v in self.verdicts if v.verdict == "warn"]


def check_data_quality(store: Store, run_id: int, expected: int) -> list[str]:
    problems = []
    rows = store.gps_gaps(run_id)
    routed = expected - store.unrouted(run_id)
    if len(rows) != routed:
        problems.append(f"run {run_id}: GPS for {len(rows)} of {routed} routed drives")
    gaps = [r["max_gap_s"] for r in rows if r["max_gap_s"] is not None and r["max_gap_s"] > 2.0]
    if gaps:
        problems.append(f"run {run_id}: {len(gaps)} drives with GPS gaps over 2 s")
    if len(store.drive_metrics(run_id)) != routed:
        problems.append(f"run {run_id}: missing trip_start/arrive events")
    return problems


def gate(store: Store, baseline: str, candidate: str) -> GateResult:
    seeds = sorted(set(store.seeds(baseline)) & set(store.seeds(candidate)))
    if len(seeds) < 3:
        raise ValueError(f"need at least 3 shared seeds, got {seeds}")
    base = {s: run_summary(store, store.run_id(baseline, s)) for s in seeds}
    cand = {s: run_summary(store, store.run_id(candidate, s)) for s in seeds}
    verdicts = [
        judge(spec, [base[s][spec.name] for s in seeds], [cand[s][spec.name] for s in seeds]) for spec in METRICS
    ]
    dq: list[str] = []
    for rel in (baseline, candidate):
        for s in seeds:
            rid = store.run_id(rel, s)
            n = store.db.execute("SELECT drives FROM runs WHERE id = ?", (rid,)).fetchone()[0]
            dq += check_data_quality(store, rid, n)
    return GateResult(baseline, candidate, seeds, verdicts, dq)
