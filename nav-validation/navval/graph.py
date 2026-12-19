"""Road graph built from an OpenStreetMap extract.

The graph is node-level: every OSM node on a drivable way is a vertex and every
pair of consecutive nodes is a directed edge (two edges unless the way is
one-way). Turn restrictions are kept as (from_way, via_node, to_way) rules and
are enforced by the router, which searches over (node, incoming way) states.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

DRIVABLE = {
    "motorway",
    "motorway_link",
    "trunk",
    "trunk_link",
    "primary",
    "primary_link",
    "secondary",
    "secondary_link",
    "tertiary",
    "tertiary_link",
    "unclassified",
    "residential",
    "living_street",
    "service",
    "road",
}

# Default speeds (km/h) by road class when a way has no usable maxspeed tag.
DEFAULT_SPEED_KPH = {
    "motorway": 90,
    "motorway_link": 50,
    "trunk": 70,
    "trunk_link": 40,
    "primary": 50,
    "primary_link": 35,
    "secondary": 40,
    "secondary_link": 30,
    "tertiary": 35,
    "tertiary_link": 25,
    "unclassified": 30,
    "residential": 25,
    "living_street": 10,
    "service": 15,
    "road": 25,
}

EARTH_RADIUS_M = 6_371_000.0


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def parse_maxspeed(value: str | None) -> float | None:
    """Return km/h for tags like '50', '30 mph', 'FR:urban'; None if unusable."""
    if not value:
        return None
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(mph)?\s*$", value)
    if not m:
        return None
    v = float(m.group(1))
    return v * 1.609344 if m.group(2) else v


@dataclass(frozen=True)
class Edge:
    u: int
    v: int
    way: int
    length_m: float
    highway: str
    maxspeed_kph: float | None  # from the maxspeed tag, None if untagged
    name: str


@dataclass(frozen=True)
class Restriction:
    kind: str  # "no" or "only"
    from_way: int
    via: int
    to_way: int


@dataclass
class RoadGraph:
    coords: dict[int, tuple[float, float]] = field(default_factory=dict)
    out_edges: dict[int, list[Edge]] = field(default_factory=dict)
    # via node -> list of restrictions applying there
    restrictions: dict[int, list[Restriction]] = field(default_factory=dict)
    ways: dict[int, list[int]] = field(default_factory=dict)  # way id -> node ids in order
    source: str = ""

    @property
    def num_nodes(self) -> int:
        return len(self.coords)

    @property
    def num_edges(self) -> int:
        return sum(len(es) for es in self.out_edges.values())

    def degree(self, node: int) -> int:
        """Number of distinct neighbours (in or out), used to spot intersections."""
        return len(self._neighbours.get(node, ()))

    def finalize(self) -> None:
        nb: dict[int, set[int]] = {}
        for u, es in self.out_edges.items():
            for e in es:
                nb.setdefault(u, set()).add(e.v)
                nb.setdefault(e.v, set()).add(u)
        self._neighbours = nb

    def add_way(self, way_id: int, nodes: list[int], tags: dict[str, str]) -> None:
        highway = tags["highway"]
        oneway = tags.get("oneway", "")
        forward, backward = True, True
        if oneway in ("yes", "true", "1") or tags.get("junction") in ("roundabout", "circular"):
            backward = False
        elif oneway == "-1":
            forward = False
        elif highway in ("motorway", "motorway_link") and oneway != "no":
            backward = False
        maxspeed = parse_maxspeed(tags.get("maxspeed"))
        name = tags.get("name", "")
        self.ways[way_id] = [n for n in nodes if n in self.coords]
        for a, b in pairwise(nodes):
            if a == b or a not in self.coords or b not in self.coords:
                continue
            length = haversine_m(*self.coords[a], *self.coords[b])
            if forward:
                self.out_edges.setdefault(a, []).append(Edge(a, b, way_id, length, highway, maxspeed, name))
            if backward:
                self.out_edges.setdefault(b, []).append(Edge(b, a, way_id, length, highway, maxspeed, name))

    def strongly_connected_largest(self) -> set[int]:
        """Largest strongly connected component of the node graph (iterative Kosaraju)."""
        nodes = list(self.coords)
        order: list[int] = []
        seen: set[int] = set()
        for s in nodes:
            if s in seen:
                continue
            seen.add(s)
            stack = [(s, iter(self.out_edges.get(s, ())))]
            while stack:
                node, it = stack[-1]
                for e in it:
                    if e.v not in seen:
                        seen.add(e.v)
                        stack.append((e.v, iter(self.out_edges.get(e.v, ()))))
                        break
                else:
                    stack.pop()
                    order.append(node)
        rev: dict[int, list[int]] = {}
        for u, es in self.out_edges.items():
            for e in es:
                rev.setdefault(e.v, []).append(u)
        assigned: set[int] = set()
        best: set[int] = set()
        for s in reversed(order):
            if s in assigned:
                continue
            comp = {s}
            assigned.add(s)
            stack2 = [s]
            while stack2:
                x = stack2.pop()
                for y in rev.get(x, ()):
                    if y not in assigned:
                        assigned.add(y)
                        comp.add(y)
                        stack2.append(y)
            if len(comp) > len(best):
                best = comp
        return best


def load_osm(path: str | Path) -> RoadGraph:
    """Load drivable roads and turn restrictions from an .osm.pbf file."""
    import osmium  # imported lazily so unit tests on synthetic graphs need no osmium

    path = str(path)
    g = RoadGraph(source=Path(path).name)
    ways: list[tuple[int, list[int], dict[str, str]]] = []
    restr: list[tuple[str, int, int, int]] = []
    for obj in osmium.FileProcessor(path).with_locations():
        if obj.is_way():
            tags = dict(obj.tags)
            if tags.get("highway") not in DRIVABLE:
                continue
            if tags.get("access") in ("no", "private") or tags.get("motor_vehicle") == "no":
                continue
            if tags.get("area") == "yes":
                continue
            node_ids = []
            for n in obj.nodes:
                if n.location.valid():
                    g.coords[n.ref] = (n.location.lat, n.location.lon)
                    node_ids.append(n.ref)
            ways.append((obj.id, node_ids, tags))
        elif obj.is_relation() and obj.tags.get("type") == "restriction":
            kind_tag = obj.tags.get("restriction", "")
            kind = "only" if kind_tag.startswith("only_") else "no" if kind_tag.startswith("no_") else ""
            frm = via = to = None
            for m in obj.members:
                if m.role == "from" and m.type == "w":
                    frm = m.ref
                elif m.role == "via" and m.type == "n":
                    via = m.ref
                elif m.role == "to" and m.type == "w":
                    to = m.ref
            if kind and frm is not None and via is not None and to is not None:
                restr.append((kind, frm, via, to))
    for way_id, node_ids, tags in ways:
        g.add_way(way_id, node_ids, tags)
    for kind, frm, via, to in restr:
        g.restrictions.setdefault(via, []).append(Restriction(kind, frm, via, to))
    g.finalize()
    return g
