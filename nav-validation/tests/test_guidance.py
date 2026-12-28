from conftest import tee
from navval.guidance import MAX_ANNOUNCE_M, MIN_ANNOUNCE_M, announce_distance_m, plan_guidance
from navval.router import Router, RouterConfig


def test_announce_distance_scales_with_speed_and_clamps():
    cfg = RouterConfig(name="t", announce_lead_s=10)
    assert announce_distance_m(cfg, 36) == 100.0
    assert announce_distance_m(cfg, 5) == MIN_ANNOUNCE_M
    assert announce_distance_m(cfg, 500) == MAX_ANNOUNCE_M


def test_units_bug_shortens_announcement_3_6x():
    good = RouterConfig(name="g")
    bad = RouterConfig(name="b", announce_units_bug=True)
    assert abs(announce_distance_m(good, 90) / announce_distance_m(bad, 90) - 3.6) < 1e-9


def test_left_turn_detected_and_announced_before_it():
    g = tee()
    route = Router(g, RouterConfig(name="t")).route(1, 4)
    ms = plan_guidance(g, route, RouterConfig(name="t"))
    assert [(m.node, m.kind) for m in ms] == [(2, "left")]
    m = ms[0]
    assert 0 <= m.announce_at_m < m.at_m
    assert not m.chained


def test_announcement_longer_than_road_is_chained_to_trip_start():
    g = tee()
    route = Router(g, RouterConfig(name="t")).route(1, 4)
    (m,) = plan_guidance(g, route, RouterConfig(name="t", announce_lead_s=500))
    assert m.chained and m.announce_at_m == 0.0
