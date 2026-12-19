import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
MAP = ROOT / "data" / "monaco.osm.pbf"


@pytest.fixture(scope="session")
def monaco():
    pytest.importorskip("osmium")
    from navval.graph import load_osm

    return load_osm(MAP)


def grid(n=4, spacing_deg=0.001, oneway=None, restrictions=()):
    """n x n street grid; way id = 1000*row+col for horizontal, 2000*.. vertical."""
    from navval.graph import Restriction, RoadGraph

    g = RoadGraph(source="grid")
    nid = lambda r, c: r * 100 + c + 1
    for r in range(n):
        for c in range(n):
            g.coords[nid(r, c)] = (43.7 + r * spacing_deg, 7.4 + c * spacing_deg)
    for r in range(n):
        tags = {"highway": "residential"}
        if oneway and ("h", r) in oneway:
            tags["oneway"] = "yes"
        g.add_way(1000 + r, [nid(r, c) for c in range(n)], tags)
    for c in range(n):
        tags = {"highway": "residential"}
        if oneway and ("v", c) in oneway:
            tags["oneway"] = "yes"
        g.add_way(2000 + c, [nid(r, c) for r in range(n)], tags)
    for kind, frm, via, to in restrictions:
        g.restrictions.setdefault(via, []).append(Restriction(kind, frm, via, to))
    g.finalize()
    return g, nid


def tee(restrictions=()):
    """A(west) - B - C(east) on way 1; D north of B on way 2; a longer detour
    A - E - D on ways 3 and 4 (E is north-west). Node ids: A=1 B=2 C=3 D=4 E=5.
    The short trip A->D turns left at B."""
    from navval.graph import Restriction, RoadGraph

    g = RoadGraph(source="tee")
    g.coords.update(
        {1: (43.700, 7.400), 2: (43.700, 7.402), 3: (43.700, 7.404), 4: (43.702, 7.402), 5: (43.703, 7.399)}
    )
    road = {"highway": "residential"}
    g.add_way(1, [1, 2, 3], road)
    g.add_way(2, [2, 4], road)
    g.add_way(3, [1, 5], road)
    g.add_way(4, [5, 4], road)
    for kind, frm, via, to in restrictions:
        g.restrictions.setdefault(via, []).append(Restriction(kind, frm, via, to))
    g.finalize()
    return g
