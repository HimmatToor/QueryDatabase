from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from typer.testing import CliRunner

from querydatabase.cli import app
from querydatabase.config import SANDBOX_SETTINGS, Settings


def plan_node_types(conn: psycopg.Connection, query: str) -> list[str]:
    row = conn.execute(f"EXPLAIN (FORMAT JSON) {query}").fetchone()
    assert row is not None

    def walk(node: dict[str, Any]) -> Iterator[str]:
        yield node["Node Type"]
        for child in node.get("Plans", []):
            yield from walk(child)

    return list(walk(row[0][0]["Plan"]))


@pytest.fixture
def events_table(ddl_conn: psycopg.Connection) -> Iterator[str]:
    ddl_conn.execute("DROP TABLE IF EXISTS it_events")
    ddl_conn.execute(
        "CREATE TABLE it_events AS "
        "SELECT g AS id, g % 1000 AS account_id FROM generate_series(1, 100000) AS g"
    )
    ddl_conn.execute("ANALYZE it_events")
    yield "it_events"
    ddl_conn.execute("DROP TABLE it_events")


def test_hypothetical_index_changes_plain_explain(
    ddl_conn: psycopg.Connection, events_table: str
) -> None:
    query = f"SELECT * FROM {events_table} WHERE account_id = 42"
    assert "Seq Scan" in plan_node_types(ddl_conn, query)

    ddl_conn.execute(f"SELECT hypopg_create_index('CREATE INDEX ON {events_table} (account_id)')")
    try:
        with_index = plan_node_types(ddl_conn, query)
        assert "Seq Scan" not in with_index
        assert {"Index Scan", "Bitmap Heap Scan"} & set(with_index)
    finally:
        ddl_conn.execute("SELECT hypopg_reset()")

    # Hypothetical indexes never touch the catalog.
    row = ddl_conn.execute(
        "SELECT count(*) FROM pg_indexes WHERE tablename = %s", (events_table,)
    ).fetchone()
    assert row == (0,)


def test_sandbox_runs_benchmark_config(ddl_conn: psycopg.Connection) -> None:
    for name, expected in SANDBOX_SETTINGS.items():
        assert ddl_conn.execute("SELECT current_setting(%s)", (name,)).fetchone() == (expected,)


def test_runner_role_is_read_only_with_timeout(settings: Settings) -> None:
    with psycopg.connect(settings.sandbox_runner_dsn) as conn:
        assert conn.execute("SHOW statement_timeout").fetchone() == ("30s",)
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("CREATE TABLE it_forbidden (id int)")


def test_app_database_has_no_hypopg(settings: Settings) -> None:
    with psycopg.connect(settings.app_dsn) as conn:
        row = conn.execute("SELECT count(*) FROM pg_available_extensions WHERE name = 'hypopg'")
        assert row.fetchone() == (1,)  # same image, so it is available...
        row = conn.execute("SELECT count(*) FROM pg_extension WHERE extname = 'hypopg'")
        assert row.fetchone() == (0,)  # ...but not installed


def test_doctor_passes() -> None:
    result = CliRunner().invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output
