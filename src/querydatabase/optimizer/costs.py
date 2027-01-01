"""Read cost of a query under an index set: HypoPG cost ratio calibrated to milliseconds.

read_ms(q, S) = base_ms(q) * (cost(q, S) / cost(q, no new index)) ** exponent

base_ms is measured (the workload's baseline pass), so only the ratio is modelled. The
exponent is fitted on train labelling measurements: log(measured time ratio) against
log(HypoPG cost ratio), a line through the origin (ratio 1 must mean no change).
"""

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import psycopg

from querydatabase.candidates.ddl import create_index
from querydatabase.contracts import IndexCandidate
from querydatabase.eval.metrics import key


def calibration_pairs(records: Sequence[Mapping[str, Any]]) -> list[tuple[float, float]]:
    """(HypoPG cost ratio, measured time ratio) for every ok measurement of a used index."""
    pairs = []
    for r in records:
        estimates = {key(e["candidate"]): e for e in r.get("candidates", [])}
        for m in r.get("measurements", []):
            e = estimates.get(key(m["candidate"]))
            if m["status"] != "ok" or e is None or not e["used_in_hypothetical_plan"]:
                continue
            ratio = e["estimated_cost_ratio"]
            measured = float(np.median(m["candidate_ms"]) / np.median(m["baseline_ms"]))
            if ratio > 0 and measured > 0:
                pairs.append((ratio, measured))
    return pairs


def fit_exponent(pairs: Sequence[tuple[float, float]]) -> dict[str, float]:
    """Least squares through the origin in log space, with fit quality on the same pairs."""
    x = np.log([p[0] for p in pairs])
    y = np.log([p[1] for p in pairs])
    exponent = float((x * y).sum() / (x * x).sum())
    residual = y - exponent * x
    return {
        "exponent": exponent,
        "pairs": len(pairs),
        "r2_log": float(1 - (residual**2).sum() / ((y - y.mean()) ** 2).sum()),
        "median_abs_log_error": float(np.median(np.abs(residual))),
        "median_abs_log_error_uncalibrated": float(np.median(np.abs(y - x))),
    }


def check(pairs: Sequence[tuple[float, float]], exponent: float) -> dict[str, float]:
    """Error of a fitted exponent on other pairs (validation)."""
    x = np.log([p[0] for p in pairs])
    y = np.log([p[1] for p in pairs])
    return {
        "pairs": len(pairs),
        "median_abs_log_error": float(np.median(np.abs(y - exponent * x))),
        "median_abs_log_error_uncalibrated": float(np.median(np.abs(y - x))),
    }


class SetCosts:
    """HypoPG cost ratios for (query, index set), cached. Planner estimates only."""

    def __init__(
        self,
        conn: psycopg.Connection,
        sql: Mapping[str, str],
        tables: Mapping[str, set[str]],  # tables each query reads
        candidates: Sequence[IndexCandidate],
        base_ms: Mapping[str, float],
        exponent: float,
    ) -> None:
        self.conn, self.sql, self.tables = conn, sql, tables
        self.candidates, self.base_ms, self.exponent = candidates, base_ms, exponent
        self.cache: dict[tuple[str, frozenset[int]], float] = {}
        self.base_cost = {q: self._cost(q, frozenset()) for q in sql}

    def _cost(self, q: str, chosen: frozenset[int]) -> float:
        self.conn.execute("SELECT public.hypopg_reset()")
        try:
            for i in sorted(chosen):
                self.conn.execute(
                    "SELECT public.hypopg_create_index(%s)",
                    (create_index(self.candidates[i]).as_string(self.conn),),
                )
            row = self.conn.execute(f"EXPLAIN (FORMAT JSON) {self.sql[q]}").fetchone()
            assert row is not None
            return float(row[0][0]["Plan"]["Total Cost"])
        finally:
            self.conn.execute("SELECT public.hypopg_reset()")

    def ratio(self, q: str, chosen: frozenset[int]) -> float:
        relevant = frozenset(i for i in chosen if self.candidates[i].table in self.tables[q])
        if not relevant:
            return 1.0
        if (q, relevant) not in self.cache:
            base = self.base_cost[q]
            self.cache[q, relevant] = self._cost(q, relevant) / base if base else 1.0
        return self.cache[q, relevant]

    def read_ms(self, q: str, chosen: frozenset[int]) -> float:
        return self.base_ms[q] * math.pow(self.ratio(q, chosen), self.exponent)
