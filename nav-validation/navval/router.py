"""A* router over (node, previous node, incoming way) states.

Searching over states rather than bare nodes is what lets the router honour
OSM turn restrictions ("no left turn from way A onto way B at node N") and ban
U-turns, both of which depend on how the vehicle arrived at a node.

A release of the router is described by a RouterConfig. The same search code
also computes the "oracle" route under the simulated world's true speeds and
turn delays, which is the yardstick for route quality.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise

from .graph import DEFAULT_SPEED_KPH, Edge, RoadGraph, bearing_deg, haversine_m

INTERSECTION_DEGREE = 3


@dataclass(frozen=True)
class RouterConfig:
    name: str
    # "class_defaults": untagged roads use per-class default speeds.
    # "flat50": untagged roads are all assumed to be 50 km/h.
    speed_profile: str = "class_defaults"
    respect_turn_restrictions: bool = True
    # "uniform": every intersection manoeuvre costs uniform_turn_s.
    # "by_direction": left/right/straight/U costs below.
    turn_cost_model: str = "uniform"
    uniform_turn_s: float = 3.0
    # Guidance: announce a manoeuvre lead_s seconds ahead at the planned speed.
    announce_lead_s: float = 10.0
    # Injected bug switch: convert km/h to m/s twice when sizing the announcement.
    announce_units_bug: bool = False
    description: str = ""

    @staticmethod
    def from_dict(d: dict) -> RouterConfig:
        return RouterConfig(**d)


def turn_angle(g: RoadGraph, a: int, b: int, c: int) -> float:
    """Signed heading change in degrees at b for a->b->c; positive = right turn."""
    h1 = bearing_deg(*g.coords[a], *g.coords[b])
    h2 = bearing_deg(*g.coords[b], *g.coords[c])
    return (h2 - h1 + 540.0) % 360.0 - 180.0


def classify_turn(angle: float) -> str:
    a = abs(angle)
    if a < 30:
        return "straight"
    if a >= 150:
        return "uturn"
    side = "right" if angle > 0 else "left"
    if a >= 110:
        return f"sharp_{side}"
    return side


PLANNED_TURN_COST_S = {
    "straight": 1.0,
    "right": 4.0,
    "left": 8.0,
    "sharp_right": 8.0,
    "sharp_left": 12.0,
    "uturn": 15.0,
}


# The router's historical speed model: the average fraction of the free-flow
# speed achieved on each road class, learned from past fleet data. A real day
# differs from this per road and overall, which is where ETA error comes from.
HISTORICAL_FACTOR = {
    "motorway": 0.75,
    "motorway_link": 0.65,
    "trunk": 0.7,
    "trunk_link": 0.65,
    "primary": 0.57,
    "primary_link": 0.61,
    "secondary": 0.61,
    "secondary_link": 0.61,
    "tertiary": 0.66,
    "tertiary_link": 0.66,
    "unclassified": 0.7,
    "residential": 0.66,
    "living_street": 0.7,
    "service": 0.61,
    "road": 0.66,
}


def free_flow_kph(edge: Edge, profile: str) -> float:
    if edge.maxspeed_kph:
        return edge.maxspeed_kph
    if profile == "flat50":
        return 50.0  # injected regression: the per-class table is gone
    return float(DEFAULT_SPEED_KPH.get(edge.highway, 25))


def planned_speed_kph(edge: Edge, profile: str) -> float:
    """Speed the router expects to drive: free-flow speed times the historical factor."""
    return free_flow_kph(edge, profile) * HISTORICAL_FACTOR.get(edge.highway, 0.66)


def is_restricted(g: RoadGraph, in_way: int | None, via: int, out_way: int) -> bool:
    if in_way is None:
        return False
    rules = g.restrictions.get(via)
    if not rules:
        return False
    for r in rules:
        if r.from_way != in_way:
            continue
        if r.kind == "no" and r.to_way == out_way:
            return True
        if r.kind == "only" and r.to_way != out_way:
            return True
    return False


@dataclass
class Route:
    nodes: list[int]
    edges: list[Edge]
    cost_s: float
    expanded: int

    @property
    def length_m(self) -> float:
        return sum(e.length_m for e in self.edges)


EdgeTime = Callable[[Edge], float]
TurnTime = Callable[[int, int, int], float]  # (prev node, via node, next node) -> seconds


def search(
    g: RoadGraph,
    origin: int,
    dest: int,
    edge_time: EdgeTime,
    turn_time: TurnTime,
    max_speed_mps: float,
    respect_restrictions: bool = True,
    use_heuristic: bool = True,
) -> Route | None:
    """A* (or Dijkstra with use_heuristic=False) from origin to dest.

    State = (node, prev_node, in_way). The heuristic is straight-line distance
    divided by the fastest speed the cost model can use, so it never
    overestimates and A* returns the same cost as Dijkstra.
    """
    if origin == dest:
        return Route([origin], [], 0.0, 0)
    dlat, dlon = g.coords[dest]

    def h(n: int) -> float:
        if not use_heuristic:
            return 0.0
        return haversine_m(*g.coords[n], dlat, dlon) / max_speed_mps

    start = (origin, -1, None)
    best: dict[tuple, float] = {start: 0.0}
    parent: dict[tuple, tuple[tuple, Edge]] = {}
    counter = 0
    heap = [(h(origin), counter, 0.0, start)]
    expanded = 0
    while heap:
        _, _, gcost, state = heapq.heappop(heap)
        if gcost > best.get(state, math.inf):
            continue
        node, prev, in_way = state
        expanded += 1
        if node == dest:
            edges: list[Edge] = []
            s = state
            while s in parent:
                s, e = parent[s]
                edges.append(e)
            edges.reverse()
            return Route([origin] + [e.v for e in edges], edges, gcost, expanded)
        for e in g.out_edges.get(node, ()):
            if e.v == prev and e.way == in_way:
                continue  # no U-turn back along the road we came in on
            if respect_restrictions and is_restricted(g, in_way, node, e.way):
                continue
            c = gcost + edge_time(e)
            if prev != -1:
                c += turn_time(prev, node, e.v)
            ns = (e.v, node, e.way)
            if c < best.get(ns, math.inf):
                best[ns] = c
                parent[ns] = (state, e)
                counter += 1
                heapq.heappush(heap, (c + h(e.v), counter, c, ns))
    return None


class Router:
    """One release of the navigation router, defined by its RouterConfig."""

    def __init__(self, g: RoadGraph, cfg: RouterConfig):
        self.g = g
        self.cfg = cfg
        speeds = [planned_speed_kph(e, cfg.speed_profile) for es in g.out_edges.values() for e in es]
        self.max_speed_mps = max(speeds) / 3.6 if speeds else 1.0

    def edge_time(self, e: Edge) -> float:
        return e.length_m / (planned_speed_kph(e, self.cfg.speed_profile) / 3.6)

    def turn_time(self, a: int, b: int, c: int) -> float:
        if self.g.degree(b) < INTERSECTION_DEGREE:
            return 0.0
        if self.cfg.turn_cost_model == "uniform":
            return self.cfg.uniform_turn_s
        return PLANNED_TURN_COST_S[classify_turn(turn_angle(self.g, a, b, c))]

    def route(self, origin: int, dest: int) -> Route | None:
        return search(
            self.g, origin, dest, self.edge_time, self.turn_time, self.max_speed_mps, self.cfg.respect_turn_restrictions
        )


def illegal_manoeuvres(g: RoadGraph, route: Route) -> list[tuple[int, int, int]]:
    """Turn-restriction violations in a route: (from_way, via_node, to_way) triples.

    This is an independent check that does not trust the router's own config.
    """
    bad = []
    for e1, e2 in pairwise(route.edges):
        if is_restricted(g, e1.way, e1.v, e2.way):
            bad.append((e1.way, e1.v, e2.way))
    return bad
