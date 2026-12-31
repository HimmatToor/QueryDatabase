"""Workload passes and set costs on the fixtures schema."""

import psycopg

from querydatabase.catalog import load_catalog
from querydatabase.config import Settings
from querydatabase.contracts import IndexCandidate
from querydatabase.optimizer import Item, costs, replay, run, writes

SQL = "SELECT count(*) FROM orders WHERE customer_id = 42"
BY_CUSTOMER = IndexCandidate(
    schema_name="fixtures", table="orders", columns=("customer_id",), source="rule"
)
BY_STATUS = IndexCandidate(
    schema_name="fixtures", table="orders", columns=("status", "customer_id"), source="rule"
)


def test_a_workload_pass_measures_reads_and_writes_and_changes_nothing(
    settings: Settings,
) -> None:
    with psycopg.connect(settings.sandbox_ddl_dsn, autocommit=True) as conn:
        conn.execute("SET search_path = fixtures")
        catalog = load_catalog(conn, "fixtures")
        write_items = writes.items(conn, "fixtures", ["orders"], catalog, seed=3)
        assert {w.id for w in write_items} == {
            "fixtures.orders.insert",
            "fixtures.orders.update",
            "fixtures.orders.delete",
        }
        before = conn.execute("SELECT count(*), sum(amount) FROM orders").fetchone()
        env = run.environment(conn, "fixtures")
        items = [Item("q", "read", SQL, 1.0), *write_items]
        base = replay.run_pass(conn, items, [])
        with_index = replay.run_pass(conn, items, [BY_CUSTOMER])
        after = replay.run_pass(conn, items, [])
        assert conn.execute("SELECT count(*), sum(amount) FROM orders").fetchone() == before
        assert run.same_environment(env, run.environment(conn, "fixtures"))
        left = conn.execute(
            "SELECT count(*) FROM pg_indexes "
            "WHERE schemaname = 'fixtures' AND indexname LIKE 'qd_%'"
        ).fetchone()
        assert left == (0,)
    assert with_index["index_bytes"][0] > 0 and len(base["timings"]["q"]) == 7
    w = {i.id: 1.0 for i in items}
    kinds = {i.id: i.kind for i in items}
    found = replay.net_saving(
        w, kinds, base["timings"], after["timings"], with_index["timings"], None, seed=1
    )
    assert found["read_saved_ms"] > 0 and found["ci95"][0] <= found["net_ms"] <= found["ci95"][1]


def test_set_costs_do_not_double_count_two_indexes_for_one_query(settings: Settings) -> None:
    with psycopg.connect(settings.sandbox_runner_dsn, autocommit=True) as conn:
        conn.execute("SET search_path = fixtures")
        set_costs = costs.SetCosts(
            conn, {"q": SQL}, {"q": {"orders"}}, [BY_CUSTOMER, BY_STATUS], {"q": 100.0}, 0.5
        )
        one, both = set_costs.ratio("q", frozenset({0})), set_costs.ratio("q", frozenset({0, 1}))
    assert one < 1.0 and both >= one * 0.999
    assert set_costs.read_ms("q", frozenset()) == 100.0
