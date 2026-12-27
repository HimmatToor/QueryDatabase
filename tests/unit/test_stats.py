import numpy as np
import pytest

from querydatabase.benchmark.stats import (
    baselines_drifted,
    is_helpful,
    median,
    speedup,
    speedup_ci,
)


def test_speedup_is_ratio_of_medians() -> None:
    assert speedup([100, 110, 90], [50, 40, 60]) == 2.0
    with pytest.raises(ValueError):
        median([])


def test_ci_is_seeded_and_brackets_clear_speedup() -> None:
    baseline = [100.0, 101.0, 99.0, 102.0, 98.0, 100.5, 99.5]
    candidate = [50.0, 51.0, 49.0, 50.5, 49.5, 50.2, 49.8]
    first = speedup_ci(baseline, candidate, seed=7)
    assert first == speedup_ci(baseline, candidate, seed=7)
    low, high = first
    assert 1.9 < low <= speedup(baseline, candidate) <= high < 2.1


def test_helpful_rule() -> None:
    baseline = [100.0] * 7
    assert is_helpful(baseline, [50.0] * 7, ci_low=1.8)
    assert not is_helpful(baseline, [90.0] * 7, ci_low=1.05)  # under 1.2x
    assert not is_helpful(baseline, [50.0] * 7, ci_low=0.95)  # interval includes 1
    assert is_helpful([8.0] * 7, [2.0] * 7, ci_low=3.0)  # saves 6 ms
    assert not is_helpful([6.0] * 7, [2.0] * 7, ci_low=2.5)  # saves 4 ms


def test_baseline_drift() -> None:
    assert not baselines_drifted([100.0, 101.0], [108.0, 109.0])
    assert baselines_drifted([100.0, 101.0], [115.0, 116.0])


def test_simulated_aa_interval_is_calibrated() -> None:
    """Identical noise on both sides: the 95% interval should exclude 1.0 about 5% of the time.

    This checks the statistics only. Real-machine drift is measured by `querydatabase aa`.
    """
    rng = np.random.default_rng(20261227)
    trials = 300
    excluded = helpful = 0
    for trial in range(trials):
        baseline = (50 * rng.lognormal(0, 0.05, 14)).tolist()
        candidate = (50 * rng.lognormal(0, 0.05, 7)).tolist()
        low, high = speedup_ci(baseline, candidate, seed=trial, resamples=2_000)
        excluded += low > 1 or high < 1
        helpful += is_helpful(baseline, candidate, low)
    assert excluded / trials < 0.08
    assert helpful == 0
