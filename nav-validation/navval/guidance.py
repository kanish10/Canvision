"""Turn-by-turn guidance: which manoeuvres to announce and where.

A manoeuvre is a heading change of 30 degrees or more at an intersection. The
heading is measured over at least LOOK_M metres on each side of the node so
that short OSM segments do not create fake turns.
"""

from __future__ import annotations

from dataclasses import dataclass

from .graph import RoadGraph, bearing_deg
from .router import INTERSECTION_DEGREE, Route, RouterConfig, classify_turn, planned_speed_kph

LOOK_M = 20.0
MIN_ANNOUNCE_M = 30.0
MAX_ANNOUNCE_M = 400.0


@dataclass(frozen=True)
class Manoeuvre:
    index: int  # position in the route's node list
    node: int
    kind: str  # right, left, sharp_left, uturn, ...
    at_m: float  # distance from route start to the manoeuvre node
    announce_at_m: float  # distance from route start where it is announced
    # True when the previous manoeuvre (or the trip start) is closer than the
    # announcement distance, so the instruction is chained onto it ("then turn
    # left") and its warning time is set by the road layout, not by guidance.
    chained: bool = False


def _point_back(g: RoadGraph, route: Route, i: int) -> int:
    dist, j = 0.0, i
    while j > 0 and dist < LOOK_M:
        dist += route.edges[j - 1].length_m
        j -= 1
    return route.nodes[j]


def _point_ahead(g: RoadGraph, route: Route, i: int) -> int:
    dist, j = 0.0, i
    while j < len(route.edges) and dist < LOOK_M:
        dist += route.edges[j].length_m
        j += 1
    return route.nodes[j]


def announce_distance_m(cfg: RouterConfig, speed_kph: float) -> float:
    speed_mps = speed_kph / 3.6
    if cfg.announce_units_bug:
        speed_mps = speed_mps / 3.6  # injected regression: unit conversion applied twice
    return min(MAX_ANNOUNCE_M, max(MIN_ANNOUNCE_M, speed_mps * cfg.announce_lead_s))


def plan_guidance(g: RoadGraph, route: Route, cfg: RouterConfig) -> list[Manoeuvre]:
    cum = [0.0]
    for e in route.edges:
        cum.append(cum[-1] + e.length_m)
    out: list[Manoeuvre] = []
    prev_at = 0.0
    for i in range(1, len(route.nodes) - 1):
        node = route.nodes[i]
        if g.degree(node) < INTERSECTION_DEGREE:
            continue
        a, c = _point_back(g, route, i), _point_ahead(g, route, i)
        h1 = bearing_deg(*g.coords[a], *g.coords[node])
        h2 = bearing_deg(*g.coords[node], *g.coords[c])
        angle = (h2 - h1 + 540.0) % 360.0 - 180.0
        kind = classify_turn(angle)
        if kind == "straight":
            continue
        approach = route.edges[i - 1]
        d = announce_distance_m(cfg, planned_speed_kph(approach, cfg.speed_profile))
        # Never announce before the previous manoeuvre (or the start).
        wanted = cum[i] - d
        announce_at = max(prev_at, wanted)
        out.append(Manoeuvre(i, node, kind, cum[i], announce_at, chained=wanted < prev_at))
        prev_at = cum[i]
    return out
