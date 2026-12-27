"""Speedup statistics for the benchmark protocol (docs/decisions.md).

Pure functions on timings in milliseconds; no database access.
"""

from collections.abc import Sequence

import numpy as np

MIN_SPEEDUP = 1.2
MIN_SAVED_MS = 5.0
CONFIDENCE = 0.95
RESAMPLES = 10_000
MAX_BASELINE_DRIFT = 0.10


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
    resamples: int = RESAMPLES,
    confidence: float = CONFIDENCE,
) -> tuple[float, float]:
    """Percentile bootstrap interval for median(baseline) / median(candidate).

    Each side is resampled independently, since the two sides are separate runs.
    """
    rng = np.random.default_rng(seed)
    b = rng.choice(np.asarray(baseline), size=(resamples, len(baseline)))
    c = rng.choice(np.asarray(candidate), size=(resamples, len(candidate)))
    ratios = np.median(b, axis=1) / np.median(c, axis=1)
    alpha = 1.0 - confidence
    low, high = np.quantile(ratios, [alpha / 2, 1 - alpha / 2])
    return float(low), float(high)


def is_helpful(baseline: Sequence[float], candidate: Sequence[float], ci_low: float) -> bool:
    """At least 1.2x faster, interval excludes 1.0, and at least 5 ms saved."""
    saved = median(baseline) - median(candidate)
    return speedup(baseline, candidate) >= MIN_SPEEDUP and ci_low > 1.0 and saved >= MIN_SAVED_MS


def baselines_drifted(before: Sequence[float], after: Sequence[float]) -> bool:
    """Whether the two baseline passes around a candidate differ by more than 10%."""
    a, b = median(before), median(after)
    return abs(a - b) / min(a, b) > MAX_BASELINE_DRIFT
