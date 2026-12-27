"""Capture EXPLAIN ANALYZE fixtures from purpose-built sandbox tables.

Each case states what it should trigger, based on how its data is built, not on
what the detectors return. Re-running overwrites tests/fixtures/plans/; review
the diff, because timings and estimates change between runs.

    uv run python scripts/capture_plan_fixtures.py   (needs `make up`)
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

from querydatabase.config import Settings

OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "plans"

SETUP = """
DROP SCHEMA IF EXISTS fixtures CASCADE;
CREATE SCHEMA fixtures;
SET search_path = fixtures;

-- 200k orders over 20k customers (10 each), uniform status 0-4, 1,000 dates.
CREATE TABLE orders AS
SELECT g AS id, 1 + (g * 7919) % 20000 AS customer_id, g % 5 AS status,
       DATE '2020-01-01' + g % 1000 AS created_at, (g % 1000) + 0.5 AS amount,
       md5(g::text) AS note
FROM generate_series(1, 200000) AS g;
ALTER TABLE orders ADD PRIMARY KEY (id);

CREATE TABLE customers AS
SELECT g AS id, g % 10 AS region, md5('c' || g) AS name FROM generate_series(1, 20000) AS g;
ALTER TABLE customers ADD PRIMARY KEY (id);

CREATE TABLE small AS SELECT g AS id, g % 10 AS v FROM generate_series(1, 100) AS g;

-- 20 accounts of 10k events; kind is independent of account (100 values).
CREATE TABLE events AS
SELECT g AS id, g % 20 AS account_id, (g / 20) % 100 AS kind FROM generate_series(1, 200000) AS g;
ALTER TABLE events ADD PRIMARY KEY (id);
CREATE INDEX events_account_idx ON events (account_id);

-- c1 and c2 are identical, so the planner's independence assumption fails.
CREATE TABLE corr AS
SELECT g AS id, g % 100 AS c1, g % 100 AS c2 FROM generate_series(1, 200000) AS g;

CREATE TABLE lookup AS SELECT g AS id, g * 4 AS k FROM generate_series(1, 5000) AS g;

ANALYZE orders, customers, small, events, corr, lookup;
"""

NO_HASH_OR_MERGE = {"enable_hashjoin": "off", "enable_mergejoin": "off"}


@dataclass
class Case:
    name: str
    description: str
    sql: str
    # (kind, node_type, relation) the detectors should report, from how the data is built.
    expected: list[tuple[str, str, str | None]]
    settings: dict[str, str] = field(default_factory=dict)
    analyze: bool = True


CASES = [
    Case(
        "seq_scan_selective",
        "10 of 200k orders match; no index on customer_id.",
        "SELECT * FROM orders WHERE customer_id = 42",
        [("seq_scan", "Seq Scan", "orders")],
    ),
    Case(
        "seq_scan_unselective",
        "Filter keeps 80% of rows; an index would not help.",
        "SELECT * FROM orders WHERE status IN (0, 1, 2, 3)",
        [],
    ),
    Case(
        "seq_scan_small_table",
        "100-row table; scanning is cheapest.",
        "SELECT * FROM small WHERE v = 3",
        [],
    ),
    Case(
        "seq_scan_no_filter",
        "Full aggregate over the table; nothing to filter.",
        "SELECT count(*) FROM orders",
        [],
    ),
    Case("pk_lookup", "Primary key lookup.", "SELECT * FROM orders WHERE id = 42", []),
    Case(
        "filter_after_index",
        "Index on account_id finds 10k rows, the kind filter keeps 100 of them.",
        "SELECT * FROM events WHERE account_id = 7 AND kind = 3",
        [("filter_after_scan", "Bitmap Heap Scan", "events")],
    ),
    Case(
        "index_no_extra_filter",
        "Index on account_id returns exactly the rows needed.",
        "SELECT * FROM events WHERE account_id = 7",
        [],
    ),
    Case(
        "disk_sort",
        "Sorting 200k rows with 64kB work_mem spills to disk.",
        "SELECT * FROM orders ORDER BY note",
        [("disk_sort", "Sort", None)],
        {"work_mem": "64kB"},
    ),
    Case(
        "memory_sort",
        "20k rows fit in the default work_mem.",
        "SELECT * FROM customers ORDER BY name",
        [],
    ),
    Case(
        "misestimate_correlated",
        "c1 = c2 always: planner estimates 1% x 1% = 20 rows, actual is 2,000.",
        "SELECT * FROM corr WHERE c1 = 1 AND c2 = 1",
        [("seq_scan", "Seq Scan", "corr"), ("row_misestimate", "Seq Scan", "corr")],
    ),
    Case(
        "nested_loop_blowup",
        "Hash and merge joins disabled and the join key is an expression, so the inner "
        "side cannot use the primary key and is rescanned thousands of times. "
        "region = 0 gives 1,000 real matches, so the join estimate stays reasonable.",
        "SELECT count(*) FROM customers c JOIN lookup l ON l.k = c.id + 0 WHERE c.region = 0",
        [("nested_loop_blowup", "Nested Loop", None)],
        NO_HASH_OR_MERGE,
    ),
    Case(
        "nested_loop_indexed",
        "Nested loop whose inner side is a primary key lookup.",
        "SELECT count(*) FROM customers c JOIN orders o ON o.id = c.id WHERE c.region = 1",
        [],
        NO_HASH_OR_MERGE,
    ),
    Case(
        "hash_join",
        "Unfiltered hash join; every row is needed.",
        "SELECT count(*) FROM customers c JOIN orders o ON o.customer_id = c.id",
        [],
    ),
    Case(
        "like_prefix",
        "About 1 in 4,096 md5 values start with 'abc'.",
        "SELECT * FROM orders WHERE note LIKE 'abc%'",
        [("seq_scan", "Seq Scan", "orders")],
    ),
    Case(
        "range_selective",
        "5 of 1,000 dates: 0.5% of rows.",
        "SELECT * FROM orders WHERE created_at BETWEEN DATE '2020-03-01' AND DATE '2020-03-05'",
        [("seq_scan", "Seq Scan", "orders")],
    ),
    Case(
        "group_by",
        "Aggregate over all rows.",
        "SELECT status, count(*) FROM orders GROUP BY status",
        [],
    ),
    Case(
        "top_n_no_index",
        "Top-N heapsort; an index could help but v1 does not flag it (known gap).",
        "SELECT * FROM orders ORDER BY amount LIMIT 10",
        [],
    ),
    Case(
        "in_subquery",
        "amount > 999 matches 200 orders in a full scan.",
        "SELECT * FROM customers WHERE id IN (SELECT customer_id FROM orders WHERE amount > 999)",
        [("seq_scan", "Seq Scan", "orders")],
    ),
    Case(
        "correlated_subquery",
        "Subplan scans all orders once per small row (100 loops) to find 10.",
        "SELECT s.id, (SELECT max(amount) FROM orders o WHERE o.customer_id = s.id) FROM small s",
        [("seq_scan", "Seq Scan", "orders")],
    ),
    Case(
        "expression_misestimate",
        "Planner uses the default 0.5% selectivity for an expression; actual is 50%.",
        "SELECT count(*) FROM orders WHERE customer_id % 2 = 0",
        [("row_misestimate", "Seq Scan", "orders")],
    ),
    Case(
        "disk_sort_filtered",
        "20% of rows sorted with 64kB work_mem.",
        "SELECT * FROM orders WHERE status = 0 ORDER BY note",
        [("disk_sort", "Sort", None)],
        {"work_mem": "64kB"},
    ),
    Case(
        "index_range",
        "Primary key range scan.",
        "SELECT id FROM orders WHERE id < 1000",
        [],
    ),
    Case(
        "plain_explain",
        "Same query as seq_scan_selective without ANALYZE: no findings.",
        "SELECT * FROM orders WHERE customer_id = 42",
        [],
        analyze=False,
    ),
    Case(
        "join_with_selective_scan",
        "Selective filter on unindexed orders.customer_id, then a primary key join.",
        "SELECT * FROM orders o JOIN customers c ON c.id = o.customer_id WHERE o.customer_id = 42",
        [("seq_scan", "Seq Scan", "orders")],
    ),
]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with psycopg.connect(Settings.from_env().sandbox_ddl_dsn) as conn:
        conn.execute(SETUP)
        conn.commit()
        for case in CASES:
            conn.execute("SET LOCAL search_path = fixtures")
            for name, value in case.settings.items():
                conn.execute("SELECT set_config(%s, %s, true)", (name, value))
            options = "ANALYZE, BUFFERS, FORMAT JSON" if case.analyze else "FORMAT JSON"
            row = conn.execute(f"EXPLAIN ({options}) {case.sql}").fetchone()
            conn.rollback()
            assert row is not None
            fixture = {
                "name": case.name,
                "description": case.description,
                "sql": case.sql,
                "settings": case.settings,
                "expected": [
                    {"kind": k, "node_type": t, "relation": r} for k, t, r in case.expected
                ],
                "explain": row[0],
            }
            path = OUT / f"{case.name}.json"
            path.write_text(json.dumps(fixture, indent=2) + "\n")
            print(f"captured {path.name}")


if __name__ == "__main__":
    main()
