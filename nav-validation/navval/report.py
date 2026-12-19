"""REPORT.md: release verdicts, metric tables, evidence drives and plots."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .gate import gate, run_summary
from .graph import load_osm
from .router import Router, RouterConfig, illegal_manoeuvres
from .store import LATE_LEAD_S, Store

PALETTE = {"base": "#2a6fdb", "cand": "#d9480f", "oracle": "#2b8a3e", "road": "#c9ccd1"}


def _fmt(v: float, unit: str) -> str:
    return f"{v:.0f}" if unit == "count" else f"{v:.2f}"


def _export_csv(store: Store, out: Path) -> Path:
    path = out / "drive_metrics.csv"
    rows = list(
        store.db.execute(
            "SELECT r.release, r.seed, m.* FROM drive_metrics m JOIN runs r ON r.id = m.run_id "
            "ORDER BY r.id, m.drive_id"
        )
    )
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(rows[0].keys())
        for r in rows:
            w.writerow([round(x, 4) if isinstance(x, float) else x for x in r])
    return path


def _plots(store: Store, g, baseline: str, results, out: Path) -> dict[str, str]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    files: dict[str, str] = {}
    releases = store.releases()

    # 1. ETA error per release, all drives pooled across seeds.
    data, labels = [], []
    for rel in releases:
        vals = [
            r[0]
            for r in store.db.execute(
                "SELECT m.eta_abs_err_pct FROM drive_metrics m JOIN runs r ON r.id = m.run_id "
                "WHERE r.release = ? AND m.category = 'random'",
                (rel,),
            )
        ]
        data.append(vals)
        labels.append(rel)
    fig, ax = plt.subplots(figsize=(8, 3.6))
    ax.boxplot(data, vert=False, showfliers=False, widths=0.6)
    ax.set_yticks(range(1, len(labels) + 1), labels)
    ax.set_xlabel("ETA error per trip (%)")
    ax.set_title("ETA error by release (random trips, all seeds)")
    ax.grid(axis="x", alpha=0.3)
    fig.tight_layout()
    fig.savefig(out / "eta_error.png", dpi=130)
    plt.close(fig)
    files["eta"] = "eta_error.png"

    # 2. Warning time before each standalone manoeuvre, baseline vs guidance bug.
    def leads(rel: str) -> list[float]:
        return [
            r[0]
            for r in store.db.execute(
                """SELECT m.t - i.t FROM events i
               JOIN events m ON m.run_id = i.run_id AND m.vehicle = i.vehicle AND m.idx = i.idx
                             AND m.type = 'manoeuvre'
               JOIN runs r ON r.id = i.run_id
               WHERE i.type = 'instruction' AND i.chained = 0 AND r.release = ?""",
                (rel,),
            )
        ]

    guidance_rel = next((r.candidate for r in results if any(v.spec.name == "late_rate" for v in r.regressions)), None)
    if guidance_rel:
        fig, ax = plt.subplots(figsize=(8, 3.2))
        bins = [i * 0.5 for i in range(0, 41)]
        ax.hist(leads(baseline), bins=bins, alpha=0.6, color=PALETTE["base"], label=baseline)
        ax.hist(leads(guidance_rel), bins=bins, alpha=0.6, color=PALETTE["cand"], label=guidance_rel)
        ax.axvline(LATE_LEAD_S, color="black", lw=1, ls="--")
        ax.text(LATE_LEAD_S + 0.2, ax.get_ylim()[1] * 0.9, f"late < {LATE_LEAD_S:.0f} s", fontsize=8)
        ax.set_xlabel("Warning time before manoeuvre (s)")
        ax.set_ylabel("Instructions")
        ax.legend(frameon=False)
        ax.grid(alpha=0.3)
        fig.tight_layout()
        fig.savefig(out / "instruction_lead.png", dpi=130)
        plt.close(fig)
        files["lead"] = "instruction_lead.png"

    # 3. Map of the drive whose route got worst under the speed-model regression.
    route_rel = next((r for r in results if any(v.spec.name.startswith("regret") for v in r.regressions)), None)
    if route_rel:
        seed = route_rel.seeds[0]
        b_run, c_run = store.run_id(baseline, seed), store.run_id(route_rel.candidate, seed)
        worst = store.worst_drives(b_run, c_run, "delta_regret", 1)[0]
        d = store.db.execute(
            "SELECT origin, dest FROM drives WHERE run_id = ? AND drive_id = ?", (b_run, worst["drive_id"])
        ).fetchone()
        cfgs = {
            n: RouterConfig.from_dict(json.loads(c))
            for n, c in store.db.execute("SELECT name, config_json FROM releases")
        }
        rb = Router(g, cfgs[baseline]).route(d["origin"], d["dest"])
        rc = Router(g, cfgs[route_rel.candidate]).route(d["origin"], d["dest"])
        fig, ax = plt.subplots(figsize=(7, 5.5))
        for u, es in g.out_edges.items():
            for e in es:
                if u < e.v or not any(x.v == u for x in g.out_edges.get(e.v, ())):
                    (a1, o1), (a2, o2) = g.coords[u], g.coords[e.v]
                    ax.plot([o1, o2], [a1, a2], color=PALETTE["road"], lw=0.4, zorder=1)
        for route, color, label in (
            (rb, PALETTE["base"], f"{baseline} ({worst['base_s']:.0f} s)"),
            (rc, PALETTE["cand"], f"{route_rel.candidate} ({worst['cand_s']:.0f} s)"),
        ):
            ax.plot(
                [g.coords[n][1] for n in route.nodes],
                [g.coords[n][0] for n in route.nodes],
                color=color,
                lw=2.2,
                label=label,
                zorder=3,
                alpha=0.85,
            )
        o, dd = g.coords[d["origin"]], g.coords[d["dest"]]
        ax.scatter([o[1], dd[1]], [o[0], dd[0]], c="black", s=25, zorder=4)
        lats = [g.coords[n][0] for n in rb.nodes + rc.nodes]
        lons = [g.coords[n][1] for n in rb.nodes + rc.nodes]
        pad = 0.003
        ax.set_xlim(min(lons) - pad, max(lons) + pad)
        ax.set_ylim(min(lats) - pad, max(lats) + pad)
        ax.set_aspect(1 / 0.72)
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_title(f"Drive {worst['drive_id']}, seed {seed}: same trip, two router releases")
        ax.legend(loc="lower left", frameon=True, fontsize=8)
        fig.tight_layout()
        fig.savefig(out / "worst_route.png", dpi=130)
        plt.close(fig)
        files["route"] = "worst_route.png"
    return files


def write_report(store: Store, baseline: str, map_path: str, out: str | Path) -> Path:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    g = load_osm(map_path)
    releases = store.releases()
    candidates = [r for r in releases if r != baseline]
    results = [gate(store, baseline, c) for c in candidates]
    cfgs = {n: json.loads(c) for n, c in store.db.execute("SELECT name, config_json FROM releases")}
    seeds = results[0].seeds
    n_drives = store.db.execute("SELECT MAX(drives) FROM runs").fetchone()[0]
    n_scen = store.db.execute(
        "SELECT COUNT(*) FROM drives WHERE category = 'restriction' AND run_id = (SELECT MIN(id) FROM runs)"
    ).fetchone()[0]
    n_restr = sum(len(v) for v in g.restrictions.values())
    n_events = store.db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    n_fixes = store.db.execute("SELECT COUNT(*) FROM gps").fetchone()[0]
    km = store.db.execute("SELECT SUM(route_m) / 1000 FROM drives").fetchone()[0]
    files = _plots(store, g, baseline, results, out)
    _export_csv(store, out)

    L: list[str] = []
    L.append("# Route-quality release gate: results\n")
    L.append(
        f"Map: OpenStreetMap extract `{g.source}` (Monaco), {g.num_nodes:,} road nodes, "
        f"{g.num_edges:,} directed road segments, "
        f"{sum(len(v) for v in g.restrictions.values())} turn restrictions.  "
    )
    L.append(
        f"Matrix: {len(releases)} router releases x {len(seeds)} seeds (simulated days of traffic) x "
        f"{n_drives} trips ({n_drives - n_scen} random trips + {n_scen} targeted trips that each "
        f"approach a turn restriction, covering {n_scen} of {n_restr}) = "
        f"{len(releases) * len(seeds) * n_drives:,} simulated drives, "
        f"{km:,.0f} km, {n_fixes:,} GPS fixes and {n_events:,} navigation events, all ingested "
        f"into SQLite and turned into metrics with SQL.\n"
    )
    L.append(
        "Every number below comes from `nav.db` built by `python -m navval run`. The world is simulated "
        "(see Limitations). v3, v4 and v5 are regressions injected on purpose to test the gate.\n"
    )

    L.append("## Verdicts\n")
    L.append("| Release | What changed | Gate | Failing metrics | For review (non-blocking) |")
    L.append("|---|---|---|---|---|")
    L.append(f"| {baseline} | {cfgs[baseline].get('description', '')} | baseline | | |")
    for r in results:
        bad = "; ".join(v.spec.label for v in r.regressions) or "none"
        warn = "; ".join(v.spec.label for v in r.warnings) or ""
        status = "**PASS**" if r.passed else "**FAIL**"
        L.append(f"| {r.candidate} | {cfgs[r.candidate].get('description', '')} | {status} | {bad} | {warn} |")
    L.append("")

    L.append("## Rule\n")
    L.append(
        "Each seed is one simulated day of traffic; all releases drive the same trips on the same days. "
        "Per seed, each metric is reduced to one number (for example the median ETA error over that "
        "day's trips). A metric regresses only if the candidate's median across seeds is worse than the "
        "baseline's by more than the relative threshold (5%, or an absolute floor for metrics near "
        "zero) **and** by more than 3x the baseline's median absolute deviation across seeds. "
        "A change past the threshold but inside the noise, where the candidate was worse on every "
        "day, is marked for review without failing the release. "
        "Turn-restriction violations and unroutable trips fail on any increase. ETA, route and "
        "instruction metrics use the random trips; violations are counted over all trips. "
        f"An instruction is late if the driver gets less than {LATE_LEAD_S:.0f} s of warning; "
        "instructions chained onto a manoeuvre less than one announcement distance earlier are "
        "counted separately, since the road layout, not guidance, sets their warning time.\n"
    )

    for r in results:
        L.append(f"## {r.candidate} vs {baseline}\n")
        L.append("| Metric | Baseline median | Baseline MAD | Candidate median | Change | Days worse | Verdict |")
        L.append("|---|---|---|---|---|---|---|")
        for v in r.verdicts:
            u = v.spec.unit
            change = f"{v.delta:+.2f} {'pts' if u == '%' else ''}".strip() if u != "count" else f"{v.delta:+.0f}"
            L.append(
                f"| {v.spec.label} ({u}) | {_fmt(v.base_median, u)} | {_fmt(v.base_mad, u)} | "
                f"{_fmt(v.cand_median, u)} | {change} | {v.verdict} |"
            )
        for p in r.data_quality:
            L.append(f"\nData quality: {p}")
        L.append("")
        seed = r.seeds[0]
        b_run, c_run = store.run_id(baseline, seed), store.run_id(r.candidate, seed)
        names = {v.spec.name for v in r.regressions}
        if names & {"regret_p50", "regret_p90", "eta_err_p50", "eta_err_p90"}:
            L.append(f"Evidence, seed {seed}: trips whose route quality changed most (same trip, same day).\n")
            L.append(
                "| Trip | Baseline time (s) | Candidate time (s) | Best possible (s) | "
                "Baseline ETA error (%) | Candidate ETA error (%) |"
            )
            L.append("|---|---|---|---|---|---|")
            for w in store.worst_drives(b_run, c_run, "delta_regret", 5):
                L.append(
                    f"| {w['drive_id']} | {w['base_s']:.0f} | {w['cand_s']:.0f} | {w['oracle_s']:.0f} | "
                    f"{w['base_eta_err']:.1f} | {w['cand_eta_err']:.1f} |"
                )
            L.append("")
        if "late_rate" in names:
            s_b = run_summary(store, b_run)
            s_c = run_summary(store, c_run)
            L.append(
                f"Evidence, seed {seed}: routes are identical; {s_c['late_rate']:.1f}% of "
                f"{s_c['standalone']:.0f} standalone instructions gave under {LATE_LEAD_S:.0f} s of warning "
                f"vs {s_b['late_rate']:.1f}% for the baseline.\n"
            )
        if "illegal" in names:
            cfg = RouterConfig.from_dict(cfgs[r.candidate])
            rows = list(
                store.db.execute(
                    "SELECT drive_id, origin, dest FROM drives WHERE run_id = ? AND illegal_manoeuvres > 0", (c_run,)
                )
            )
            L.append(f"Evidence, seed {seed}: {len(rows)} trips plan a turn that an OSM restriction forbids.\n")
            L.append("| Trip | From way | Via node | To way | OSM restriction |")
            L.append("|---|---|---|---|---|")
            router = Router(g, cfg)
            for row in rows[:5]:
                route = router.route(row["origin"], row["dest"])
                for frm, via, to in illegal_manoeuvres(g, route):
                    kinds = [f"{x.kind}_* to way {x.to_way}" for x in g.restrictions[via] if x.from_way == frm]
                    L.append(f"| {row['drive_id']} | {frm} | {via} | {to} | {'; '.join(kinds)} |")
            L.append("")

    L.append("## Plots\n")
    if "route" in files:
        L.append(f"![worst route]({files['route']})\n")
    L.append(f"![ETA error]({files['eta']})\n")
    if "lead" in files:
        L.append(f"![instruction lead]({files['lead']})\n")

    L.append("## Limitations\n")
    L.append(
        "- The world is simulated: speeds start from OSM posted speeds (or class defaults), then a seeded "
        "daily slowdown, per-road congestion and turn delays by direction are applied. No real vehicle "
        "data is used. GPS fixes are synthetic (1 Hz, 4 m noise)."
    )
    L.append(
        "- The router plans with a historical speed model; the gap between that model and the simulated "
        'day is what ETA error measures. The "best possible" route is A* with perfect knowledge of the day.'
    )
    L.append(
        "- The map is the Monaco extract shipped with OSRM's test data (OpenStreetMap, 2016 snapshot, "
        "ODbL). Monaco is small and dense, so trips are short (0.8 to 3.5 km straight-line)."
    )
    L.append(
        "- v3, v4 and v5 are deliberate bugs. The point is to show that the gate catches each one with "
        "the right metric and passes the safe change (v2).\n"
    )
    path = out / "REPORT.md"
    path.write_text("\n".join(L))
    (out / "summary.json").write_text(
        json.dumps(
            {
                "baseline": baseline,
                "seeds": seeds,
                "drives_per_run": n_drives,
                "restriction_scenarios": n_scen,
                "restrictions_in_map": n_restr,
                "gps_fixes": n_fixes,
                "events": n_events,
                "km": km,
                "gates": [
                    {
                        "candidate": r.candidate,
                        "passed": r.passed,
                        "metrics": {
                            v.spec.name: {
                                "base_median": v.base_median,
                                "base_mad": v.base_mad,
                                "cand_median": v.cand_median,
                                "verdict": v.verdict,
                            }
                            for v in r.verdicts
                        },
                    }
                    for r in results
                ],
            },
            indent=2,
        )
    )
    return path
