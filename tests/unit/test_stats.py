import math

import numpy as np
import pytest

from querydatabase.benchmark.stats import (
    baselines_drifted,
    fit_pass_noise,
    is_helpful,
    median,
    pass_sigma,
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
    assert not baselines_drifted([0.1, 0.1], [0.5, 0.5])  # +400% but under 1 ms


def test_pass_noise_widens_interval_around_point() -> None:
    baseline = [100.0 + 0.1 * i for i in range(14)]
    candidate = [50.0 + 0.1 * i for i in range(7)]
    relative_only = (0.0, 0.05)
    narrow = speedup_ci(baseline, candidate, seed=1)
    wide = speedup_ci(baseline, candidate, seed=1, noise=relative_only)
    single = speedup_ci(baseline, candidate, seed=1, noise=relative_only, baseline_passes=1)
    point = speedup(baseline, candidate)
    assert wide[0] < narrow[0] <= point <= narrow[1] < wide[1]
    assert single[0] < wide[0] and single[1] > wide[1]  # one baseline pass: more pass noise
    # With almost no run noise the half-width is ~1.96 * 0.05 * sqrt(1.5) in log space.
    assert math.log(point / wide[0]) == pytest.approx(1.96 * 0.05 * math.sqrt(1.5), rel=0.05)


def test_pass_sigma_has_absolute_and_relative_parts() -> None:
    assert pass_sigma(0.5, 0.01, 1.0) == pytest.approx(math.hypot(0.5, 0.01))
    assert pass_sigma(0.5, 0.01, 10_000.0) == pytest.approx(0.01, rel=0.01)  # long: relative


def test_fit_recovers_known_noise_model() -> None:
    rng = np.random.default_rng(5)
    absolute, relative = 0.4, 0.01
    pairs = []
    for duration in [2.0, 5.0, 20.0, 80.0, 700.0] * 200:
        sigma = pass_sigma(absolute, relative, duration)
        a, b = duration * np.exp(rng.normal(0, sigma, 2))
        pairs.append(([float(a)], [float(b)]))
    fitted = fit_pass_noise(pairs)
    assert fitted[0] == pytest.approx(absolute, rel=0.15)
    assert fitted[1] == pytest.approx(relative, rel=0.25)


def test_fit_skips_sub_millisecond_pairs() -> None:
    with pytest.raises(ValueError):
        fit_pass_noise([([0.1], [0.2]), ([0.3], [0.4])])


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
