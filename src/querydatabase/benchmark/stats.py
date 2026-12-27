"""Speedup statistics for the benchmark protocol (docs/decisions.md).

Pure functions on timings in milliseconds; no database access.
"""

import math
from collections.abc import Sequence
from statistics import NormalDist

import numpy as np

MIN_SPEEDUP = 1.2
MIN_SAVED_MS = 5.0
CONFIDENCE = 0.95
RESAMPLES = 10_000
MAX_BASELINE_DRIFT = 0.10
MIN_DRIFT_MS = 1.0  # sub-millisecond jitter is scheduler noise, not drift
MIN_PROFILE_MS = 1.0  # passes faster than this are left out of the noise estimate


def median(timings: Sequence[float]) -> float:
    if len(timings) == 0:
        raise ValueError("no timings")
    return float(np.median(timings))


def speedup(baseline: Sequence[float], candidate: Sequence[float]) -> float:
    return median(baseline) / median(candidate)


def speedup_ci(
    baseline: Sequence[float],
    candidate: Sequence[float],
    *,
    seed: int,
    noise: tuple[float, float] | None = None,
    baseline_passes: int = 2,
    resamples: int = RESAMPLES,
    confidence: float = CONFIDENCE,
) -> tuple[float, float]:
    """Interval for median(baseline) / median(candidate).

    The percentile bootstrap covers run-to-run noise within a pass. Runs within a
    pass are correlated, so each pass also shifts as a whole. `noise` is the fitted
    (absolute_ms, relative) pass-noise model from the A/A profile. The candidate is
    one pass and the baseline averages `baseline_passes`, so the log ratio gains a
    pass-level variance of sigma_c^2 + sigma_b^2 / baseline_passes, combined with each
    side of the bootstrap interval in quadrature.
    """
    rng = np.random.default_rng(seed)
    b = rng.choice(np.asarray(baseline), size=(resamples, len(baseline)))
    c = rng.choice(np.asarray(candidate), size=(resamples, len(candidate)))
    ratios = np.median(b, axis=1) / np.median(c, axis=1)
    alpha = 1.0 - confidence
    low, high = (float(q) for q in np.quantile(ratios, [alpha / 2, 1 - alpha / 2]))
    if noise is None:
        return low, high

    sigma_b = pass_sigma(*noise, median(baseline))
    sigma_c = pass_sigma(*noise, median(candidate))
    point = math.log(speedup(baseline, candidate))
    extra = NormalDist().inv_cdf(1 - alpha / 2) * math.sqrt(
        sigma_c**2 + sigma_b**2 / baseline_passes
    )
    return (
        math.exp(point - math.hypot(point - math.log(low), extra)),
        math.exp(point + math.hypot(math.log(high) - point, extra)),
    )


def is_helpful(baseline: Sequence[float], candidate: Sequence[float], ci_low: float) -> bool:
    """At least 1.2x faster, interval excludes 1.0, and at least 5 ms saved."""
    saved = median(baseline) - median(candidate)
    return speedup(baseline, candidate) >= MIN_SPEEDUP and ci_low > 1.0 and saved >= MIN_SAVED_MS


def baselines_drifted(before: Sequence[float], after: Sequence[float]) -> bool:
    """The two baseline passes differ by more than 10% and by more than 1 ms."""
    a, b = median(before), median(after)
    return abs(a - b) > MIN_DRIFT_MS and abs(a - b) / min(a, b) > MAX_BASELINE_DRIFT


def pass_sigma(absolute_ms: float, relative: float, duration_ms: float) -> float:
    """SD of log(pass median) for a pass of this duration.

    A pass shifts by a fixed jitter (absolute_ms) plus a share of its length
    (relative), so in log terms sigma = sqrt((absolute_ms / t)^2 + relative^2).
    """
    return math.hypot(absolute_ms / duration_ms, relative)


def fit_pass_noise(
    pairs: Sequence[tuple[Sequence[float], Sequence[float]]],
) -> tuple[float, float]:
    """Fit (absolute_ms, relative) from pairs of passes over an identical setup.

    For two passes, d = log(m1 / m2) has E[d^2 / 2] = a^2 / t^2 + r^2, which is linear
    in a^2 and r^2. d^2 is far noisier for short passes (its variance grows with
    sigma^4), so plain least squares lets them dominate; iteratively reweighted least
    squares with weights 1 / predicted^2 approximates the Gaussian maximum likelihood.
    Both terms are kept >= 0. Pairs faster than MIN_PROFILE_MS are skipped.
    """
    xs, ys = [], []
    for a, b in pairs:
        ma, mb = median(a), median(b)
        if min(ma, mb) >= MIN_PROFILE_MS:
            xs.append(1.0 / ((ma + mb) / 2) ** 2)
            ys.append(math.log(ma / mb) ** 2 / 2)
    if len(xs) < 2:
        raise ValueError("need at least two pass pairs at or above the profile threshold")
    x, y = np.asarray(xs), np.asarray(ys)
    design = np.column_stack([x, np.ones_like(x)])
    weights = np.ones_like(x)
    a2 = r2 = 0.0
    for _ in range(20):
        sw = np.sqrt(weights)
        (a2, r2), *_ = np.linalg.lstsq(design * sw[:, None], y * sw, rcond=None)
        a2, r2 = max(float(a2), 0.0), max(float(r2), 0.0)
        predicted = np.maximum(a2 * x + r2, 1e-12)
        weights = 1.0 / predicted**2
    return math.sqrt(a2), math.sqrt(r2)
