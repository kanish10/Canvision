"""End to end on the real Monaco map: simulate, ingest, SQL metrics, gate."""

import gzip
import json

import pytest

from conftest import MAP, ROOT
from navval.gate import gate
from navval.runner import run_matrix
from navval.store import Store


@pytest.fixture(scope="module")
def db(tmp_path_factory, monaco):
    out = tmp_path_factory.mktemp("nav")
    rels = [
        ROOT / "releases" / f"{n}.json"
        for n in ("v1-baseline", "v3-flat-speed", "v4-guidance-units", "v5-no-restrictions")
    ]
    path = run_matrix(MAP, rels, [1, 2, 3], 25, out, workers=1, log=lambda *_: None)
    store = Store(path)
    yield store, out
    store.close()


def test_telemetry_is_complete(db):
    store, out = db
    run = store.run_id("v1-baseline", 1)
    rows = store.drive_metrics(run)
    random_trips = [r for r in rows if r["category"] == "random"]
    scenarios = [r for r in rows if r["category"] == "restriction"]
    assert len(random_trips) == 25 and len(scenarios) >= 20
    gaps = store.gps_gaps(run)
    assert len(gaps) == len(rows) and max(r["max_gap_s"] for r in gaps) <= 1.0 + 1e-9
    with gzip.open(out / "telemetry" / "telemetry-v1-baseline-s1.jsonl.gz", "rt") as f:
        types = {json.loads(line)["type"] for line in f}
    assert {"trip_start", "instruction", "manoeuvre", "arrive", "gps"} <= types


def test_baseline_routes_are_legal_and_near_best(db):
    store, _ = db
    for r in store.drive_metrics(store.run_id("v1-baseline", 2)):
        assert r["illegal_manoeuvres"] == 0
        assert r["regret_pct"] >= -1e-3  # never faster than the perfect-knowledge route (ms rounding)


def test_gate_names_the_right_metric_for_each_injected_bug(db):
    store, _ = db
    expected = {
        "v3-flat-speed": {"eta_err_p50", "regret_p90"},
        "v4-guidance-units": {"late_rate"},
        "v5-no-restrictions": {"illegal"},
    }
    for cand, must in expected.items():
        res = gate(store, "v1-baseline", cand)
        assert not res.passed, cand
        assert not res.data_quality
        names = {v.spec.name for v in res.regressions}
        assert must <= names, (cand, names)
    # The guidance bug leaves routes untouched, so route metrics must not move.
    res = gate(store, "v1-baseline", "v4-guidance-units")
    assert {v.spec.name for v in res.regressions} == {"late_rate"}


def test_baseline_against_itself_passes(db):
    store, _ = db
    assert gate(store, "v1-baseline", "v1-baseline").passed
