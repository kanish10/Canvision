from navval.gate import MetricSpec, judge

SPEC = MetricSpec("eta_err_p50", "ETA", "%", 0.05, 0.5)


def test_clean_regression_caught():
    v = judge(SPEC, [10.0, 10.2, 9.9, 10.1, 10.0], [12.0, 12.1, 11.9, 12.2, 12.0])
    assert v.verdict == "regression"


def test_small_change_inside_threshold_not_flagged():
    v = judge(SPEC, [10.0, 10.2, 9.9, 10.1, 10.0], [10.3, 10.4, 10.2, 10.3, 10.3])
    assert v.verdict == "ok"


def test_noisy_baseline_needs_bigger_change():
    noisy = [6.0, 10.0, 8.0, 12.0, 9.0]
    assert judge(SPEC, noisy, [x + 2.0 for x in noisy]).verdict == "warn"  # inside noise: review, not fail
    assert judge(SPEC, noisy, [x + 8.0 for x in noisy]).verdict == "regression"


def test_improvement_path():
    v = judge(SPEC, [10.0, 10.2, 9.9, 10.1, 10.0], [7.0, 7.1, 6.9, 7.2, 7.0])
    assert v.verdict == "improvement"


def test_abs_floor_for_metrics_near_zero():
    late = MetricSpec("late_rate", "late", "%", 0.05, 1.0)
    assert judge(late, [0.0] * 5, [0.4] * 5).verdict == "ok"
    assert judge(late, [0.0] * 5, [3.0] * 5).verdict == "regression"


def test_zero_tolerance():
    illegal = MetricSpec("illegal", "illegal", "count", zero_tolerance=True)
    assert judge(illegal, [0.0] * 5, [0.0, 0.0, 1.0, 1.0, 1.0]).verdict == "regression"
    assert judge(illegal, [0.0] * 5, [0.0] * 5).verdict == "ok"


def test_consistent_shift_inside_noise_is_flagged_for_review_not_failed():
    noisy = [6.0, 12.5, 16.0, 5.3, 6.1]
    v = judge(SPEC, noisy, [x + 1.3 for x in noisy])
    assert v.verdict == "warn" and v.worse_seeds == 5
    mixed = [x + (1.3 if i % 2 else -0.2) for i, x in enumerate(noisy)]
    assert judge(SPEC, noisy, mixed).verdict == "ok"
