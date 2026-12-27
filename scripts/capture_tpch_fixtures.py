"""Capture plans for the 22 TPC-H queries so unit tests cover them without a database.

make load-tpch && uv run python scripts/capture_tpch_fixtures.py
"""

import json
from pathlib import Path

import psycopg

from querydatabase.analyzer.analyze import explain_with_fallback
from querydatabase.catalog import load_catalog
from querydatabase.config import Settings
from querydatabase.datasets import tpch

OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "tpch"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with psycopg.connect(Settings.from_env().sandbox_runner_dsn, autocommit=True) as conn:
        conn.execute("SELECT set_config('search_path', %s, false)", (tpch.SCHEMA,))
        catalog = load_catalog(conn, tpch.SCHEMA)
        (OUT / "catalog.json").write_text(json.dumps(catalog, indent=2) + "\n")
        for query_id, query in tpch.queries().items():
            explain, timed_out = explain_with_fallback(conn, query)
            fixture = {"query_id": query_id, "timed_out": timed_out, "explain": explain}
            (OUT / f"{query_id}.json").write_text(json.dumps(fixture, indent=2) + "\n")
            print(f"captured {query_id}{' (timed out, plain EXPLAIN)' if timed_out else ''}")


if __name__ == "__main__":
    main()
