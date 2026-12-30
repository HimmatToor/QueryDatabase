"""Score ranked picks against measured outcomes, with bootstrap intervals over queries.

A pick is identified by IndexCandidate.key. Its outcome is a measurement from labelling
or from `eval --measure-missing`; a pick nobody measured is unknown and never a hit.
Definitions (SPEC section 10), for a budget of k picks:
- hit@k: share of improvable queries with a helpful index among the first k picks.
- regret: share of the best measured time saving that the first pick loses, on
  improvable queries. Saving is 1 - 1/speedup, floored at 0, so regret is in [0, 1]
  and recommending nothing has regret 1.
- speedup shortfall: geometric mean of best measured speedup / first pick's speedup,
  on improvable queries (1 = always the best). Regret compresses large speedups (10x
  and 20x save 90% and 95%); the shortfall shows that the 10x pick is 2x slower.
- false-positive rate: share of unimprovable queries that got any recommendation.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from querydatabase.benchmark.stats import is_helpful
from querydatabase.contracts import IndexCandidate

BUDGET = 3
RESAMPLES = 2_000
CONFIDENCE = 0.95

Key = tuple[str, str, tuple[str, ...], frozenset[str]]


def key(candidate: Mapping[str, Any] | IndexCandidate) -> Key:
    if not isinstance(candidate, IndexCandidate):
        candidate = IndexCandidate.model_validate(candidate)
    return candidate.key


@dataclass(frozen=True)
class Outcome:
    status: str
    speedup: float | None
    helpful: bool

    @property
    def saving(self) -> float:
        if self.status != "ok" or self.speedup is None:
            return 0.0
        return max(0.0, 1.0 - 1.0 / self.speedup)

    @property
    def effective_speedup(self) -> float:
        """Speedup floored at 1, matching the floored saving."""
        if self.status != "ok" or self.speedup is None:
            return 1.0
        return max(1.0, self.speedup)


def outcome(measurement: Mapping[str, Any]) -> Outcome:
    ok = measurement["status"] == "ok"
    helpful = ok and is_helpful(
        measurement["baseline_ms"], measurement["candidate_ms"], measurement["ci_low"]
    )
    return Outcome(measurement["status"], measurement["speedup"], helpful)


def outcomes(
    record: Mapping[str, Any], extra: Iterable[Mapping[str, Any]] = ()
) -> dict[Key, Outcome]:
    """Measured outcome per candidate. Labelling measurements win over extra ones."""
    found = {key(m["candidate"]): outcome(m) for m in extra}
    found |= {key(m["candidate"]): outcome(m) for m in record["measurements"]}
    return found


@dataclass(frozen=True)
class QueryScore:
    query_id: str
    schema: str
    improvable: bool
    hit1: bool
    hit3: bool
    regret: float  # only meaningful when improvable
    log_shortfall: float  # log(best speedup / first pick's), only when improvable
    recommended: bool
    unknown: int  # picks within the budget nobody measured


def score(
    query_id: str,
    schema: str,
    picks: Sequence[IndexCandidate],
    measured: Mapping[Key, Outcome],
    budget: int = BUDGET,
) -> QueryScore:
    picks = list(picks)[:budget]
    found = [measured.get(p.key) for p in picks]
    helpful = [o for o in measured.values() if o.helpful]
    improvable = bool(helpful)
    best = max((o.saving for o in helpful), default=0.0)
    best_speedup = max((o.effective_speedup for o in helpful), default=1.0)
    first = found[0] if found else None
    return QueryScore(
        query_id=query_id,
        schema=schema,
        improvable=improvable,
        hit1=bool(found) and found[0] is not None and found[0].helpful,
        hit3=any(o is not None and o.helpful for o in found),
        regret=max(0.0, (best - (first.saving if first else 0.0)) / best) if improvable else 0.0,
        log_shortfall=math.log(best_speedup / (first.effective_speedup if first else 1.0))
        if improvable
        else 0.0,
        recommended=bool(picks),
        unknown=sum(o is None for o in found),
    )


def _columns(scores: Sequence[QueryScore]) -> dict[str, np.ndarray]:
    return {
        "improvable": np.array([s.improvable for s in scores], dtype=float),
        "hit1": np.array([s.hit1 for s in scores], dtype=float),
        "hit3": np.array([s.hit3 for s in scores], dtype=float),
        "regret": np.array([s.regret for s in scores], dtype=float),
        "log_shortfall": np.array([s.log_shortfall for s in scores], dtype=float),
        "recommended": np.array([s.recommended for s in scores], dtype=float),
    }


def _rates(c: dict[str, np.ndarray], idx: np.ndarray) -> dict[str, np.ndarray]:
    """Metrics for each row of resampled indices; NaN where a denominator is empty."""
    imp = c["improvable"][idx]
    unimp = 1.0 - imp
    with np.errstate(invalid="ignore", divide="ignore"):
        hit1 = (c["hit1"][idx] * imp).sum(-1) / imp.sum(-1)
        fp = (c["recommended"][idx] * unimp).sum(-1) / unimp.sum(-1)
        return {
            "hit_at_1": hit1,
            "hit_at_3": (c["hit3"][idx] * imp).sum(-1) / imp.sum(-1),
            "regret": (c["regret"][idx] * imp).sum(-1) / imp.sum(-1),
            "speedup_shortfall": np.exp((c["log_shortfall"][idx] * imp).sum(-1) / imp.sum(-1)),
            "false_positive_rate": fp,
            "balanced_score": 0.5 * hit1 + 0.5 * (1.0 - fp),  # the tuning objective
        }


def _point(value: float) -> float | None:
    return None if np.isnan(value) else float(value)


def summarize(
    scores: Sequence[QueryScore], seed: int, resamples: int = RESAMPLES
) -> dict[str, Any]:
    """Point estimates with percentile bootstrap intervals, resampling queries."""
    n = len(scores)
    out: dict[str, Any] = {
        "queries": n,
        "improvable": sum(s.improvable for s in scores),
        "unknown_picks": sum(s.unknown for s in scores),
    }
    if n == 0:
        return out
    c = _columns(scores)
    points = _rates(c, np.arange(n))
    rng = np.random.default_rng(seed)
    boot = _rates(c, rng.integers(0, n, size=(resamples, n)))
    alpha = (1.0 - CONFIDENCE) / 2
    for name, value in points.items():
        samples = boot[name][~np.isnan(boot[name])]
        interval = np.quantile(samples, [alpha, 1 - alpha]) if samples.size else [np.nan] * 2
        out[name] = {
            "value": _point(float(value)),
            "ci95": [_point(float(v)) for v in interval],
        }
    return out


def paired_difference(
    a: Sequence[QueryScore], b: Sequence[QueryScore], seed: int, resamples: int = RESAMPLES
) -> dict[str, Any]:
    """Metric of a minus metric of b on the same queries, with a paired bootstrap."""
    by_id = {s.query_id: s for s in b}
    if sorted(by_id) != sorted(s.query_id for s in a):
        raise ValueError("paired comparison needs the same queries on both sides")
    b = [by_id[s.query_id] for s in a]
    n = len(a)
    ca, cb = _columns(a), _columns(b)
    idx = np.random.default_rng(seed).integers(0, n, size=(resamples, n))
    out: dict[str, Any] = {}
    full = np.arange(n)
    pa, pb, ba, bb = _rates(ca, full), _rates(cb, full), _rates(ca, idx), _rates(cb, idx)
    alpha = (1.0 - CONFIDENCE) / 2
    for name in pa:
        diff = ba[name] - bb[name]
        diff = diff[~np.isnan(diff)]
        interval = np.quantile(diff, [alpha, 1 - alpha]) if diff.size else [np.nan] * 2
        out[name] = {
            "value": _point(float(pa[name] - pb[name])),
            "ci95": [_point(float(v)) for v in interval],
        }
    return out


def balanced_score(scores: Sequence[QueryScore]) -> float:
    """Tuning objective: mean of hit@1 on improvable and 1 - FP rate on unimprovable queries."""
    improvable = [s for s in scores if s.improvable]
    unimprovable = [s for s in scores if not s.improvable]
    hit = sum(s.hit1 for s in improvable) / len(improvable) if improvable else 0.0
    fp = sum(s.recommended for s in unimprovable) / len(unimprovable) if unimprovable else 0.0
    return 0.5 * hit + 0.5 * (1.0 - fp)
