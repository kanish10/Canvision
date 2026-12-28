from itertools import pairwise

from conftest import grid, tee
from navval.router import Router, RouterConfig, illegal_manoeuvres, search

CFG = RouterConfig(name="t")


def test_astar_matches_dijkstra_on_monaco(monaco):
    from navval.runner import choose_pairs

    r = Router(monaco, CFG)
    for o, d in choose_pairs(monaco, 15, seed=7):
        a = r.route(o, d)
        dj = search(monaco, o, d, r.edge_time, r.turn_time, r.max_speed_mps, True, use_heuristic=False)
        assert abs(a.cost_s - dj.cost_s) < 1e-6
        assert a.expanded <= dj.expanded


def test_oneway_is_respected():
    g, nid = grid(3, oneway={("h", 0)})
    # Row 0 is one-way west->east: no edge from (0,1) back to (0,0).
    assert all(e.v != nid(0, 0) for e in g.out_edges[nid(0, 1)])
    route = Router(g, CFG).route(nid(0, 2), nid(0, 0))
    assert route is not None and nid(1, 2) in route.nodes  # detours via row 1


def test_turn_restriction_forces_detour_and_is_detected():
    free = Router(tee(), CFG).route(1, 4)
    assert free.nodes == [1, 2, 4]
    banned = tee(restrictions=[("no", 1, 2, 2)])
    legal = Router(banned, CFG).route(1, 4)
    assert legal.nodes == [1, 5, 4]
    assert illegal_manoeuvres(banned, legal) == []
    ignoring = Router(banned, RouterConfig(name="bug", respect_turn_restrictions=False)).route(1, 4)
    assert ignoring.nodes == [1, 2, 4]
    assert illegal_manoeuvres(banned, ignoring) == [(1, 2, 2)]


def test_only_restriction():
    only_straight = tee(restrictions=[("only", 1, 2, 1)])  # at B, from way 1 only straight on
    route = Router(only_straight, CFG).route(1, 4)
    assert route.nodes == [1, 5, 4]
    assert illegal_manoeuvres(only_straight, route) == []
    assert illegal_manoeuvres(
        only_straight, Router(only_straight, RouterConfig(name="bug", respect_turn_restrictions=False)).route(1, 4)
    ) == [(1, 2, 2)]


def test_no_u_turn_back_along_same_road():
    g, nid = grid(3)
    route = Router(g, CFG).route(nid(0, 0), nid(0, 2))
    for e1, e2 in pairwise(route.edges):
        assert not (e2.v == e1.u and e2.way == e1.way)


def test_flat_speed_bug_prefers_untagged_minor_roads(monaco):
    from navval.router import planned_speed_kph

    edges = [e for es in monaco.out_edges.values() for e in es]
    res = next(e for e in edges if e.highway == "residential" and not e.maxspeed_kph)
    assert planned_speed_kph(res, "flat50") > 1.9 * planned_speed_kph(res, "class_defaults")
    tagged = next(e for e in edges if e.maxspeed_kph)
    assert planned_speed_kph(tagged, "flat50") == planned_speed_kph(tagged, "class_defaults")
