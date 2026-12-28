"""Simulated world and simulated fleet drives.

World: the ground truth the router never sees. Each seed is one "day" of
traffic: a global slowdown, per-road congestion, and turn delays at
intersections that depend on turn direction. Speeds start from the posted
speed (maxspeed tag, else the per-class default) and only go down.

Drive: a simulated vehicle follows a planned route through the world and emits
fleet telemetry: a trip_start event carrying the router's ETA, 1 Hz GPS fixes
with noise, an instruction event when each manoeuvre is announced, a
manoeuvre event when the vehicle reaches it, and an arrive event. The metrics
stage reads only this telemetry (plus the oracle reference), like a real
fleet-data pipeline would.
"""

from __future__ import annotations

import bisect
import math
import random
import zlib
from dataclasses import dataclass

from .graph import DEFAULT_SPEED_KPH, Edge, RoadGraph
from .guidance import Manoeuvre
from .router import INTERSECTION_DEGREE, Route, classify_turn, search, turn_angle

CONGESTION = {  # typical fraction of posted speed actually achieved, by class
    "motorway": 0.85,
    "motorway_link": 0.75,
    "trunk": 0.8,
    "trunk_link": 0.75,
    "primary": 0.65,
    "primary_link": 0.7,
    "secondary": 0.7,
    "secondary_link": 0.7,
    "tertiary": 0.75,
    "tertiary_link": 0.75,
    "unclassified": 0.8,
    "residential": 0.75,
    "living_street": 0.8,
    "service": 0.7,
    "road": 0.75,
}
TRUE_TURN_DELAY_S = {"straight": 2.0, "right": 5.0, "left": 9.0, "sharp_right": 9.0, "sharp_left": 14.0, "uturn": 18.0}
GPS_SIGMA_M = 4.0
M_PER_DEG_LAT = 111_320.0


def _rng(*parts: object) -> random.Random:
    return random.Random(zlib.crc32(":".join(map(str, parts)).encode()))


class World:
    def __init__(self, g: RoadGraph, seed: int):
        self.g = g
        self.seed = seed
        self.global_factor = _rng("global", seed).uniform(0.75, 1.0)
        self._way_factor: dict[int, float] = {}
        self._turn_factor: dict[tuple[int, str], float] = {}
        speeds = [self.speed_kph(e) for es in g.out_edges.values() for e in es]
        self.max_speed_mps = max(speeds) / 3.6

    def speed_kph(self, e: Edge) -> float:
        posted = e.maxspeed_kph or float(DEFAULT_SPEED_KPH.get(e.highway, 25))
        f = self._way_factor.get(e.way)
        if f is None:
            r = _rng("way", self.seed, e.way)
            f = CONGESTION.get(e.highway, 0.75) * math.exp(r.gauss(0.0, 0.2))
            f = min(f, 1.0)
            self._way_factor[e.way] = f
        return max(3.0, posted * f * self.global_factor)

    def edge_time(self, e: Edge) -> float:
        return e.length_m / (self.speed_kph(e) / 3.6)

    def turn_time(self, a: int, b: int, c: int) -> float:
        if self.g.degree(b) < INTERSECTION_DEGREE:
            return 0.0
        kind = classify_turn(turn_angle(self.g, a, b, c))
        key = (b, kind)
        f = self._turn_factor.get(key)
        if f is None:
            f = _rng("turn", self.seed, b, kind).uniform(0.6, 1.4)
            self._turn_factor[key] = f
        return TRUE_TURN_DELAY_S[kind] * f

    def oracle(self, origin: int, dest: int) -> Route | None:
        """Best legal route with perfect knowledge of today's conditions."""
        return search(self.g, origin, dest, self.edge_time, self.turn_time, self.max_speed_mps, True)

    def route_time(self, route: Route) -> float:
        t = sum(self.edge_time(e) for e in route.edges)
        for k in range(1, len(route.nodes) - 1):
            t += self.turn_time(route.nodes[k - 1], route.nodes[k], route.nodes[k + 1])
        return t


@dataclass
class DriveResult:
    events: list[dict]
    gps: list[tuple]  # (t, lat, lon, speed_mps)
    actual_s: float


def drive(world: World, route: Route, manoeuvres: list[Manoeuvre], vehicle: str, planned_eta_s: float) -> DriveResult:
    g = world.g
    n = len(route.nodes)
    arrive = [0.0] * n  # time the vehicle reaches node k
    depart = [0.0] * n  # time it leaves node k (after any intersection delay)
    cum = [0.0] * n
    speed = []
    t = 0.0
    for k, e in enumerate(route.edges):
        if 0 < k:
            t += world.turn_time(route.nodes[k - 1], route.nodes[k], route.nodes[k + 1])
        depart[k] = t
        v = world.speed_kph(e) / 3.6
        speed.append(v)
        t += e.length_m / v
        arrive[k + 1] = t
        cum[k + 1] = cum[k] + e.length_m
    total = t

    def time_at(x: float) -> float:
        k = min(max(bisect.bisect_right(cum, x) - 1, 0), len(route.edges) - 1)
        return depart[k] + (x - cum[k]) / speed[k]

    events = [
        {
            "t": 0.0,
            "vehicle": vehicle,
            "type": "trip_start",
            "eta_s": round(planned_eta_s, 3),
            "route_m": round(cum[-1], 1),
            "manoeuvres": len(manoeuvres),
        }
    ]
    for m in manoeuvres:
        events.append(
            {
                "t": round(time_at(m.announce_at_m), 3),
                "vehicle": vehicle,
                "type": "instruction",
                "idx": m.index,
                "kind": m.kind,
                "chained": int(m.chained),
            }
        )
        events.append(
            {"t": round(arrive[m.index], 3), "vehicle": vehicle, "type": "manoeuvre", "idx": m.index, "kind": m.kind}
        )
    events.append({"t": round(total, 3), "vehicle": vehicle, "type": "arrive"})
    events.sort(key=lambda ev: ev["t"])

    # 1 Hz GPS with Gaussian noise; the vehicle sits on the node while it waits.
    r = _rng("gps", world.seed, vehicle)
    gps = []
    k = 0
    for s in range(int(total) + 1):
        ts = float(s)
        while k < len(route.edges) - 1 and ts >= depart[k + 1]:
            k += 1
        if ts < depart[k]:  # waiting at node k
            lat, lon = g.coords[route.nodes[k]]
            v = 0.0
        else:
            frac = min(1.0, (ts - depart[k]) * speed[k] / route.edges[k].length_m)
            (la1, lo1), (la2, lo2) = g.coords[route.nodes[k]], g.coords[route.nodes[k + 1]]
            lat, lon = la1 + (la2 - la1) * frac, lo1 + (lo2 - lo1) * frac
            v = speed[k] if frac < 1.0 else 0.0
        dlat = r.gauss(0, GPS_SIGMA_M) / M_PER_DEG_LAT
        dlon = r.gauss(0, GPS_SIGMA_M) / (M_PER_DEG_LAT * math.cos(math.radians(lat)))
        gps.append((ts, round(lat + dlat, 7), round(lon + dlon, 7), round(v, 2)))
    return DriveResult(events, gps, total)
