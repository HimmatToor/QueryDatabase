"""All 22 TPC-H queries through the analyzer offline (scripts/capture_tpch_fixtures.py)."""

import json
from pathlib import Path
from typing import Any

import pytest

from querydatabase.analyzer.analyze import analyze_plan
from querydatabase.analyzer.sql import extract_features
from querydatabase.catalog import Catalog
from querydatabase.datasets import tpch

FIXTURES = Path(__file__).parents[1] / "fixtures" / "tpch"
CATALOG: Catalog = json.loads((FIXTURES / "catalog.json").read_text())
QUERIES = tpch.queries()


def test_all_22_queries_present() -> None:
    assert sorted(QUERIES) == [f"q{i:02d}" for i in range(1, 23)]
    assert sorted(p.stem for p in FIXTURES.glob("q*.json")) == sorted(QUERIES)


@pytest.mark.parametrize("query_id", sorted(QUERIES))
def test_query_analyzes(query_id: str) -> None:
    features = extract_features(QUERIES[query_id], CATALOG, tpch.SCHEMA)
    assert features.tables, "every TPC-H query reads at least one table"
    assert all(t.schema_name == tpch.SCHEMA for t in features.tables)

    fixture: dict[str, Any] = json.loads((FIXTURES / f"{query_id}.json").read_text())
    result = analyze_plan(fixture["explain"])
    assert result.plan.analyzed != fixture["timed_out"]
    for finding in result.findings:
        assert 0.0 <= finding.severity <= 1.0


def test_q17_join_and_correlation_columns() -> None:
    lineitem = {t.table: t for t in extract_features(QUERIES["q17"], CATALOG, tpch.SCHEMA).tables}[
        "lineitem"
    ]
    assert lineitem.join == ("l_partkey",)
