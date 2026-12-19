"""Run releases of the router through simulated fleet drives.

For each seed (one day of traffic) every release drives the same set of
origin/destination pairs, so baseline and candidate are compared pair by pair
under identical conditions. Telemetry is written as gzipped JSON lines per
run, then ingested into SQLite, where SQL turns it into metrics.
"""

from __future__ import annotations

import gzip
import json
import random
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from itertools import pairwise
from pathlib import Path

from .graph import RoadGraph, haversine_m, load_osm
from .guidance import plan_guidance
from .router import Router, RouterConfig, illegal_manoeuvres
from .sim import World, drive
from .store import Store

OD_SEED = 20261219


def load_release(path: str | Path) -> RouterConfig:
    return RouterConfig.from_dict(json.loads(Path(path).read_text()))


def choose_pairs(
    g: RoadGraph, n: int, min_m: float = 800.0, max_m: float = 3500.0, seed: int = OD_SEED
) -> list[tuple[int, int]]:
    """Origin/destination pairs inside the largest strongly connected component
    that the reference router (default config) can route between."""
    nodes = sorted(g.strongly_connected_largest())
    rng = random.Random(seed)
    ref = Router(g, RouterConfig(name="reference"))
    pairs: list[tuple[int, int]] = []
    tries = 0
    while len(pairs) < n and tries < n * 50:
        tries += 1
        o, d = rng.choice(nodes), rng.choice(nodes)
        if not (min_m <= haversine_m(*g.coords[o], *g.coords[d]) <= max_m):
            continue
        if ref.route(o, d) is None:
            continue
        pairs.append((o, d))
    if len(pairs) < n:
        raise RuntimeError(f"only found {len(pairs)} routable pairs out of {n}")
    return pairs


def restriction_pairs(g: RoadGraph) -> list[tuple[int, int, int]]:
    """Targeted trips that exercise turn restrictions.

    For each restriction, try short trips from a node on the from-way to a node
    just past the via node on a way the restriction forbids. Keep a trip only if
    a router that ignores restrictions really would take the banned turn and a
    legal route still exists. Returns (origin, dest, via) triples, one per
    restriction that could be covered.
    """
    free = Router(g, RouterConfig(name="no-restrictions", respect_turn_restrictions=False))
    legal = Router(g, RouterConfig(name="reference"))
    out: list[tuple[int, int, int]] = []
    seen: set[tuple[int, int, int]] = set()
    for via in sorted(g.restrictions):
        for r in g.restrictions[via]:
            if (r.from_way, via, r.to_way) in seen or r.from_way not in g.ways:
                continue
            seen.add((r.from_way, via, r.to_way))
            frm = g.ways[r.from_way]
            if via not in frm:
                continue
            i = frm.index(via)
            approaches = [frm[j] for j in (i - 2, i - 1, i + 1, i + 2) if 0 <= j < len(frm)]
            exits = [
                e.v
                for e in g.out_edges.get(via, ())
                if (r.kind == "no" and e.way == r.to_way) or (r.kind == "only" and e.way != r.to_way)
            ]
            found = False
            for o in approaches:
                for x in exits:
                    nxt = [e.v for e in g.out_edges.get(x, ()) if e.v != via] or [x]
                    for d in [x, *nxt]:
                        if o == d:
                            continue
                        rf = free.route(o, d)
                        if rf is None or not any(
                            e1.way == r.from_way
                            and e1.v == via
                            and e2.way != r.from_way
                            and ((r.kind == "no" and e2.way == r.to_way) or (r.kind == "only" and e2.way != r.to_way))
                            for e1, e2 in pairwise(rf.edges)
                        ):
                            continue
                        if legal.route(o, d) is None:
                            continue
                        out.append((o, d, via))
                        found = True
                        break
                    if found:
                        break
                if found:
                    break
    return out


def _run_seed(args) -> list[dict]:
    g, configs, pairs, n_random, seed, outdir = args
    world = World(g, seed)
    oracles = [world.oracle(o, d) for o, d in pairs]
    out = []
    for cfg in configs:
        router = Router(g, cfg)
        path = Path(outdir) / f"telemetry-{cfg.name}-s{seed}.jsonl.gz"
        drives = []
        with gzip.open(path, "wt", compresslevel=5) as f:
            for i, ((o, d), oracle) in enumerate(zip(pairs, oracles, strict=True)):
                vehicle = f"veh-{i:04d}"
                route = router.route(o, d)
                row = {
                    "drive_id": i,
                    "vehicle": vehicle,
                    "origin": o,
                    "dest": d,
                    "category": "random" if i < n_random else "restriction",
                    "route_found": int(route is not None),
                    "route_m": None,
                    "oracle_s": world.route_time(oracle),
                    "illegal_manoeuvres": 0,
                    "route_ways": None,
                }
                if route is None:
                    drives.append(row)
                    continue
                row["route_m"] = route.length_m
                row["illegal_manoeuvres"] = len(illegal_manoeuvres(g, route))
                ways = []
                for e in route.edges:
                    if not ways or ways[-1] != e.way:
                        ways.append(e.way)
                row["route_ways"] = json.dumps(ways)
                drives.append(row)
                res = drive(world, route, plan_guidance(g, route, cfg), vehicle, route.cost_s)
                for ev in res.events:
                    f.write(json.dumps(ev) + "\n")
                for t, lat, lon, v in res.gps:
                    f.write(
                        json.dumps({"t": t, "vehicle": vehicle, "type": "gps", "lat": lat, "lon": lon, "speed_mps": v})
                        + "\n"
                    )
        out.append({"release": cfg.name, "seed": seed, "telemetry": str(path), "drives": drives})
    return out


def run_matrix(
    map_path: str | Path,
    release_paths: list[str | Path],
    seeds: list[int],
    n_drives: int,
    outdir: str | Path,
    workers: int = 2,
    log=print,
) -> Path:
    outdir = Path(outdir)
    (outdir / "telemetry").mkdir(parents=True, exist_ok=True)
    g = load_osm(map_path)
    log(
        f"map {g.source}: {g.num_nodes} nodes, {g.num_edges} directed edges, "
        f"{sum(len(v) for v in g.restrictions.values())} turn restrictions"
    )
    configs = [load_release(p) for p in release_paths]
    pairs = choose_pairs(g, n_drives)
    scenarios = restriction_pairs(g)
    n_restr = sum(len(v) for v in g.restrictions.values())
    log(
        f"  {len(pairs)} random trips + {len(scenarios)} turn-restriction scenario trips "
        f"(covering {len(scenarios)} of {n_restr} restrictions)"
    )
    all_pairs = pairs + [(o, d) for o, d, _ in scenarios]
    (outdir / "pairs.json").write_text(json.dumps({"random": pairs, "restriction": scenarios}))
    store = Store(outdir / "nav.db")
    for cfg in configs:
        store.put_release(cfg.name, asdict(cfg))
    jobs = [(g, configs, all_pairs, len(pairs), s, outdir / "telemetry") for s in seeds]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for results in pool.map(_run_seed, jobs):
            for r in results:
                run_id = store.new_run(r["release"], r["seed"], len(all_pairs), g.source)
                store.put_drives(run_id, r["drives"])
                n = store.ingest_telemetry(run_id, r["telemetry"])
                log(f"  {r['release']:<22} seed {r['seed']}: {n} telemetry records")
    store.db.commit()
    store.close()
    return outdir / "nav.db"
