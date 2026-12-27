"""Synthetic schema load and query generation against the sandbox (small scale)."""

from collections import Counter
from dataclasses import replace

import psycopg
import pytest

from querydatabase.analyzer.sql import extract_features
from querydatabase.catalog import load_catalog
from querydatabase.config import Settings
from querydatabase.datagen import queries
from querydatabase.datagen.schemas import generate
from querydatabase.datasets import synthetic, tpch

# Own schema name, so the test never replaces the full-size syn_billing dataset schema.
TINY = replace(generate("billing", 2026, scale=0.01), name="it_billing")


@pytest.fixture(scope="module")
def tiny_schema(settings: Settings) -> str:
    synthetic.load(settings.sandbox_ddl_dsn, TINY)
    return TINY.name


def test_loaded_rows_and_foreign_keys(settings: Settings, tiny_schema: str) -> None:
    with psycopg.connect(settings.sandbox_runner_dsn) as conn:
        for table in TINY.tables:
            row = conn.execute(f"SELECT count(*) FROM {tiny_schema}.{table.name}").fetchone()
            assert row == (table.rows,)
        fks = queries.catalog_foreign_keys(conn, tiny_schema)
    declared = {(t.name, c.name) for t in TINY.tables for c in t.columns if c.references}
    assert {(k.table, k.column) for k in fks} == declared


def test_generated_queries_parse_run_and_repeat(settings: Settings, tiny_schema: str) -> None:
    with psycopg.connect(settings.sandbox_runner_dsn, autocommit=True) as conn:
        first = queries.generate(conn, tiny_schema, 80, seed=5)
        again = queries.generate(conn, tiny_schema, 80, seed=5)
        catalog = load_catalog(conn, tiny_schema)
        assert first == again
        assert len(first) == 80 and len({q.sql for q in first}) == 80
        assert len(Counter(q.shape for q in first)) >= 6
        for q in first:
            extract_features(q.sql, catalog, tiny_schema)
            conn.execute(f"EXPLAIN {q.sql}")
            assert " id = " not in q.sql.replace("_id = ", "")  # no primary-key filters


def test_tpch_queries_use_spec_relationships(settings: Settings) -> None:
    fks = [queries.ForeignKey(*k) for k in tpch.FOREIGN_KEYS]
    with psycopg.connect(settings.sandbox_runner_dsn, autocommit=True) as conn:
        generated = queries.generate(conn, tpch.SCHEMA, 40, seed=1, foreign_keys=fks)
    assert any(q.shape.startswith("join") for q in generated)
