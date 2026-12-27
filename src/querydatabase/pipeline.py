"""End-to-end flows used by the CLI: recommend (estimates only), benchmark, A/A test."""

from dataclasses import dataclass
from typing import Any

import psycopg

from querydatabase.analyzer.sql import extract_features
from querydatabase.benchmark import runner, sandbox
from querydatabase.benchmark.stats import is_helpful
from querydatabase.candidates.rules import rule_candidates
from querydatabase.candidates.validator import Estimate, columns_exist, dedupe, estimate
from querydatabase.catalog import load_catalog, load_table_info
from querydatabase.contracts import IndexCandidate, Measurement, QueryFeatures


@dataclass(frozen=True)
class Recommendation:
    features: QueryFeatures
    estimates: list[Estimate]  # every valid candidate, best HypoPG estimate first

    @property
    def to_measure(self) -> list[Estimate]:
        return [e for e in self.estimates if e.worth_measuring]


def recommend(conn: psycopg.Connection, query: str, schema: str) -> Recommendation:
    """Rule candidates, validated and ranked by HypoPG estimated cost. Nothing is built."""
    conn.execute("SELECT set_config('search_path', %s, false)", (schema,))
    catalog = load_catalog(conn, schema)
    features = extract_features(query, catalog, schema)
    tables = {t.table: load_table_info(conn, schema, t.table) for t in features.tables}
    candidates = [c for c in dedupe(rule_candidates(features, tables)) if columns_exist(c, catalog)]
    estimates = sorted(estimate(conn, query, candidates), key=lambda e: e.cost_ratio)
    return Recommendation(features, estimates)


@dataclass(frozen=True)
class BenchmarkRun:
    environment: dict[str, Any]
    environment_id: str
    recommendation: Recommendation
    measurements: list[Measurement]


def benchmark(
    ddl_dsn: str,
    query_id: str,
    query: str,
    schema: str,
    top: int,
    seed: int,
    noise: tuple[float, float] | None = None,
) -> BenchmarkRun:
    """Measure the `top` candidates HypoPG rates best. Holds the sandbox lock throughout."""
    with psycopg.connect(ddl_dsn, autocommit=True) as conn, sandbox.benchmark_lock(conn):
        recommendation = recommend(conn, query, schema)
        details = sandbox.environment(conn, schema)
        env_id = sandbox.environment_id(details)
        chosen = [e.candidate for e in recommendation.to_measure[:top]]
        measurements = runner.measure(conn, query_id, query, chosen, env_id, seed, noise)
    return BenchmarkRun(details, env_id, recommendation, measurements)


def unused_candidate(features: QueryFeatures, rows: dict[str, float]) -> IndexCandidate | None:
    """An index the query cannot use: a column of its largest table that no predicate,
    join, GROUP BY or ORDER BY touches. Used for A/A trials."""
    for table in sorted(features.tables, key=lambda t: -rows.get(t.table, 0.0)):
        active = {*table.equality, *table.range, *table.join, *table.group_by, *table.order_by}
        spare = [c for c in table.referenced if c not in active]
        if spare:
            return IndexCandidate(
                schema_name=table.schema_name,
                table=table.table,
                columns=(spare[-1],),
                source="rule",
            )
    return None


def aa_trials(
    ddl_dsn: str,
    query_id: str,
    query: str,
    schema: str,
    trials: int,
    seed: int,
    noise: tuple[float, float] | None = None,
) -> tuple[str, IndexCandidate, list[Measurement]]:
    """Run `trials` A/A comparisons that build an index the planner should not use."""
    with psycopg.connect(ddl_dsn, autocommit=True) as conn, sandbox.benchmark_lock(conn):
        conn.execute("SELECT set_config('search_path', %s, false)", (schema,))
        features = extract_features(query, load_catalog(conn, schema), schema)
        rows = {t.table: load_table_info(conn, schema, t.table).rows for t in features.tables}
        candidate = unused_candidate(features, rows)
        if candidate is None:
            raise ValueError(f"{query_id}: no column the query leaves unused")
        env_id = sandbox.environment_id(sandbox.environment(conn, schema))
        return (
            env_id,
            candidate,
            runner.measure(conn, query_id, query, [candidate] * trials, env_id, seed, noise),
        )


def aa_suite() -> list[tuple[str, str, str]]:
    """(query_id, schema, sql) from sub-millisecond to about a second.

    Needs `querydatabase load fixtures` and `load tpch --sf 0.1`.
    """
    from querydatabase.datasets import tpch

    queries = tpch.queries()
    return [
        ("fixtures_pk_lookup", "fixtures", "SELECT * FROM orders WHERE id = 42"),
        ("fixtures_seq_scan", "fixtures", "SELECT * FROM orders WHERE customer_id = 42"),
        ("tpch_q06", tpch.SCHEMA, queries["q06"]),
        ("tpch_q03", tpch.SCHEMA, queries["q03"]),
        ("tpch_q01", tpch.SCHEMA, queries["q01"]),
    ]


def aa_summary(measurements: list[Measurement]) -> dict[str, Any]:
    """Valid trials are 'ok' with the decoy index unused; anything else is reported, not hidden."""
    valid = [m for m in measurements if m.status == "ok" and not m.index_used]
    helpful = sum(is_helpful(m.baseline_ms, m.candidate_ms, m.ci_low or 0.0) for m in valid)
    excludes_one = sum((m.ci_low or 0.0) > 1.0 or (m.ci_high or 0.0) < 1.0 for m in valid)
    return {
        "trials": len(measurements),
        "valid_trials": len(valid),
        "index_used": sum(m.index_used for m in measurements),
        "status_counts": {
            s: sum(m.status == s for m in measurements)
            for s in sorted({m.status for m in measurements})
        },
        "helpful": helpful,
        "helpful_rate": helpful / len(valid) if valid else None,
        "ci_excludes_one": excludes_one,
        "ci_excludes_one_rate": excludes_one / len(valid) if valid else None,
    }
