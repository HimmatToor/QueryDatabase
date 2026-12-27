"""Validate, deduplicate and HypoPG-filter candidates before anything is built.

HypoPG costs are planner estimates. They decide what is worth measuring and are
saved as a ranker feature; they are never reported as a speedup.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import psycopg

from querydatabase.analyzer.plan import parse_plan
from querydatabase.candidates.ddl import create_index
from querydatabase.catalog import Catalog
from querydatabase.contracts import IndexCandidate

MIN_COST_REDUCTION = 0.10


@dataclass(frozen=True)
class Estimate:
    candidate: IndexCandidate
    base_cost: float  # planner total cost without the index
    cost: float  # planner total cost with the hypothetical index
    used: bool  # the plan uses the hypothetical index

    @property
    def cost_ratio(self) -> float:
        return self.cost / self.base_cost if self.base_cost else 1.0

    @property
    def worth_measuring(self) -> bool:
        return self.used and self.cost_ratio <= 1.0 - MIN_COST_REDUCTION


def dedupe(candidates: Iterable[IndexCandidate]) -> list[IndexCandidate]:
    """One candidate per index identity; a candidate from both sources becomes 'both'."""
    merged: dict[object, IndexCandidate] = {}
    for candidate in candidates:
        previous = merged.get(candidate.key)
        if previous is None:
            merged[candidate.key] = candidate
        elif previous.source != candidate.source:
            merged[candidate.key] = previous.model_copy(update={"source": "both"})
    return list(merged.values())


def columns_exist(candidate: IndexCandidate, catalog: Catalog) -> bool:
    """All columns exist on the table (model output can name columns that do not)."""
    columns = catalog.get(candidate.table, {})
    return all(c in columns for c in (*candidate.columns, *candidate.include))


def estimate(
    conn: psycopg.Connection, query: str, candidates: list[IndexCandidate]
) -> list[Estimate]:
    """Planner cost with each candidate as a hypothetical index, one at a time."""
    base_cost = _plan(conn, query)["Plan"]["Total Cost"]
    estimates = []
    conn.execute("SELECT public.hypopg_reset()")
    try:
        for candidate in candidates:
            row = conn.execute(
                "SELECT indexrelid, indexname FROM public.hypopg_create_index(%s)",
                (create_index(candidate).as_string(conn),),
            ).fetchone()
            assert row is not None
            oid, name = row
            explain = _plan(conn, query)
            plan = parse_plan(explain)
            used = any(node.index_name == name for node in plan.root.walk())
            estimates.append(Estimate(candidate, base_cost, plan.root.total_cost, used))
            conn.execute("SELECT public.hypopg_drop_index(%s)", (oid,))
    finally:
        conn.execute("SELECT public.hypopg_reset()")
    return estimates


def _plan(conn: psycopg.Connection, query: str) -> Any:
    row = conn.execute(f"EXPLAIN (FORMAT JSON) {query}").fetchone()
    assert row is not None
    return row[0][0]
