"""The measurement protocol: shared baselines, warm-up, drift retries, censored timeouts.

Order for one query: B, C1, B, C2, B, ... Each candidate is compared with the two
baseline passes around it (pooled). Timings are client wall-clock around plain
execution, never EXPLAIN ANALYZE.
"""

import time
from dataclasses import dataclass

import psycopg

from querydatabase.analyzer.plan import parse_plan
from querydatabase.benchmark import sandbox
from querydatabase.benchmark.stats import baselines_drifted, speedup, speedup_ci
from querydatabase.contracts import IndexCandidate, Measurement

WARMUP_RUNS = 2
MEASURED_RUNS = 7
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class _CandidateRun:
    timings: tuple[float, ...] | None  # None on timeout
    used: bool
    bytes: int
    build_ms: float


def _timed_runs(conn: psycopg.Connection, query: str) -> tuple[float, ...]:
    """Warm-up runs are discarded. Raises QueryCanceled on statement timeout."""
    timings = []
    for run in range(WARMUP_RUNS + MEASURED_RUNS):
        started = time.perf_counter()
        conn.execute(query).fetchall()
        if run >= WARMUP_RUNS:
            timings.append((time.perf_counter() - started) * 1000)
    return tuple(timings)


def _baseline(conn: psycopg.Connection, query: str) -> tuple[float, ...] | None:
    try:
        with sandbox.baseline_pass(conn):
            return _timed_runs(conn, query)
    except psycopg.errors.QueryCanceled:
        return None


def _candidate(conn: psycopg.Connection, query: str, candidate: IndexCandidate) -> _CandidateRun:
    built: sandbox.BuiltIndex | None = None
    used = False
    try:
        with sandbox.candidate_pass(conn, candidate) as built:
            row = conn.execute(f"EXPLAIN (FORMAT JSON) {query}").fetchone()
            assert row is not None
            used = any(n.index_name == built.name for n in parse_plan(row[0]).root.walk())
            timings = _timed_runs(conn, query)
        return _CandidateRun(timings, used, built.bytes, built.build_ms)
    except psycopg.errors.QueryCanceled:
        if built is None:
            raise  # the build itself timed out; treated as a build failure
        return _CandidateRun(None, used, built.bytes, built.build_ms)


def measure(
    conn: psycopg.Connection,
    query_id: str,
    query: str,
    candidates: list[IndexCandidate],
    environment_id: str,
    seed: int,
) -> list[Measurement]:
    """Measure each candidate against shared baselines. Needs an autocommit qp_ddl connection."""

    def record(candidate: IndexCandidate, status: str, **fields: object) -> Measurement:
        defaults: dict[str, object] = {
            "baseline_ms": (),
            "candidate_ms": (),
            "speedup": None,
            "ci_low": None,
            "ci_high": None,
            "index_used": False,
            "index_bytes": 0,
            "build_ms": 0.0,
            "attempts": 1,
        }
        return Measurement.model_validate(
            defaults
            | fields
            | {
                "query_id": query_id,
                "candidate": candidate,
                "status": status,
                "environment_id": environment_id,
            }
        )

    before = _baseline(conn, query)
    if before is None:
        return [record(c, "baseline_timeout") for c in candidates]

    results = []
    for position, candidate in enumerate(candidates):
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                run = _candidate(conn, query, candidate)
            except psycopg.Error:  # CREATE INDEX failed or timed out
                results.append(record(candidate, "build_failed", attempts=attempt))
                break
            after = _baseline(conn, query)
            if after is None:
                results.append(record(candidate, "baseline_timeout", attempts=attempt))
                break
            index = {"index_used": run.used, "index_bytes": run.bytes, "build_ms": run.build_ms}
            pooled = before + after
            if run.timings is None:
                results.append(
                    record(
                        candidate,
                        "candidate_timeout",
                        baseline_ms=pooled,
                        attempts=attempt,
                        **index,
                    )
                )
                before = after
                break
            drifted = baselines_drifted(before, after)
            if drifted and attempt < MAX_ATTEMPTS:
                before = after  # the new baseline opens the retry
                continue
            fields = {"baseline_ms": pooled, "candidate_ms": run.timings, "attempts": attempt}
            if drifted:
                results.append(record(candidate, "unstable", **fields, **index))
            else:
                low, high = speedup_ci(pooled, run.timings, seed=seed + position)
                results.append(
                    record(
                        candidate,
                        "ok",
                        speedup=speedup(pooled, run.timings),
                        ci_low=low,
                        ci_high=high,
                        **fields,
                        **index,
                    )
                )
            before = after
            break
    return results
