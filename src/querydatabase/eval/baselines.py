"""Non-learned recommenders. Each maps a labelled record to ranked picks (at most the budget).

Every method except "no new index" skips queries under 5 ms: no index can save the 5 ms
that "helpful" requires, so the advisor never recommends one there (docs/decisions.md).
"""

import random
from collections.abc import Callable
from typing import Any

from querydatabase.benchmark.stats import MIN_SAVED_MS
from querydatabase.candidates.validator import MIN_COST_REDUCTION
from querydatabase.contracts import IndexCandidate
from querydatabase.eval.metrics import BUDGET

Method = Callable[[dict[str, Any]], list[IndexCandidate]]
HYPOPG_MAX_RATIO = 1.0 - MIN_COST_REDUCTION


def too_fast(record: dict[str, Any]) -> bool:
    return bool(record["probe_ms"] < MIN_SAVED_MS)


def no_index(record: dict[str, Any]) -> list[IndexCandidate]:
    return []


def random_measured(seed: int) -> Method:
    """A seeded shuffle of the measured candidates: the sanity floor for ranking."""

    def pick(record: dict[str, Any]) -> list[IndexCandidate]:
        if too_fast(record):
            return []
        pool = [IndexCandidate.model_validate(m["candidate"]) for m in record["measurements"]]
        random.Random(f"{seed}:{record['query_id']}").shuffle(pool)
        return pool[:BUDGET]

    return pick


def rules_only(record: dict[str, Any]) -> list[IndexCandidate]:
    """Rule candidates in the order the rules produce them, no estimates."""
    if too_fast(record):
        return []
    rules = [c for c in record["candidates"] if c["origin"] == "rule"]
    return [IndexCandidate.model_validate(c["candidate"]) for c in rules[:BUDGET]]


def hypopg_cost(max_ratio: float = HYPOPG_MAX_RATIO) -> Method:
    """Lowest estimated cost ratio first, among candidates the hypothetical plan uses."""

    def pick(record: dict[str, Any]) -> list[IndexCandidate]:
        if too_fast(record):
            return []
        usable = [
            c
            for c in record["candidates"]
            if c["used_in_hypothetical_plan"] and c["estimated_cost_ratio"] <= max_ratio
        ]
        usable.sort(key=lambda c: c["estimated_cost_ratio"])
        return [IndexCandidate.model_validate(c["candidate"]) for c in usable[:BUDGET]]

    return pick
