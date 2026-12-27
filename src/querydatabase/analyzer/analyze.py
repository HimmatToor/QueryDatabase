"""Run the analyzer end to end: catalog, SQL features, EXPLAIN ANALYZE, findings.

Queries run as the read-only sandbox role, whose statement_timeout caps ANALYZE.
This path is local mode only; the public API never accepts SQL text.
"""

from typing import Any

import psycopg

from querydatabase.analyzer.detectors import detect
from querydatabase.analyzer.plan import parse_plan
from querydatabase.analyzer.sql import Catalog, extract_features
from querydatabase.contracts import Analysis


def load_catalog(conn: psycopg.Connection, schema: str) -> Catalog:
    rows = conn.execute(
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = %s ORDER BY table_name, ordinal_position",
        (schema,),
    ).fetchall()
    catalog: Catalog = {}
    for table, column, data_type in rows:
        catalog.setdefault(table, {})[column] = data_type
    return catalog


def analyze_sql(dsn: str, query: str, schema: str = "public") -> Analysis:
    """Analyze one SELECT. Falls back to plain EXPLAIN if ANALYZE times out."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("SELECT set_config('search_path', %s, false)", (schema,))
        # Parsing first rejects anything but a single SELECT before it reaches Postgres.
        features = extract_features(query, load_catalog(conn, schema), schema)
        explain, timed_out = explain_with_fallback(conn, query)

    plan = parse_plan(explain)
    return Analysis(features=features, plan=plan, findings=tuple(detect(plan)), timed_out=timed_out)


def analyze_plan(explain: str | list[Any] | dict[str, Any]) -> Analysis:
    """Analyze saved EXPLAIN (FORMAT JSON) output, without a database."""
    plan = parse_plan(explain)
    return Analysis(features=None, plan=plan, findings=tuple(detect(plan)))


def explain_with_fallback(conn: psycopg.Connection, query: str) -> tuple[Any, bool]:
    """EXPLAIN ANALYZE output, or plain EXPLAIN plus timed_out=True on statement timeout."""
    try:
        return _explain(conn, "ANALYZE, BUFFERS, FORMAT JSON", query), False
    except psycopg.errors.QueryCanceled:
        return _explain(conn, "FORMAT JSON", query), True


def _explain(conn: psycopg.Connection, options: str, query: str) -> Any:
    row = conn.execute(f"EXPLAIN ({options}) {query}").fetchone()
    if row is None:
        raise RuntimeError("EXPLAIN returned no rows")
    return row[0]
