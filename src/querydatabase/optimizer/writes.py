"""The write side of a workload, and the time each index adds to it (SPEC section 9).

Writes are generated from the catalog, never taken from users or models. Per table
with a single integer primary key: an INSERT copying up to 100 existing rows under new
ids, an UPDATE of one seeded column on up to 100 rows (non-key, not a foreign key, a
type we can change safely), and a DELETE of up to 100 rows from tables no foreign key
references. They run as qp_ddl (qp_runner is read-only) inside a pass that is always
rolled back, and each timed run is undone by its own savepoint, so data never changes.

In PostgreSQL a DELETE does not touch indexes (cleanup is left to VACUUM), so its
measured overhead should be near zero; it is kept so the workload is complete.
"""

import random
import time
from collections.abc import Sequence
from typing import Any

import psycopg
from psycopg import sql

from querydatabase.benchmark import runner
from querydatabase.optimizer import Item

BATCH_ROWS = 100
CHANGES = {
    "smallint": "{} + 1",
    "integer": "{} + 1",
    "bigint": "{} + 1",
    "numeric": "{} + 1",
    "double precision": "{} + 1",
    "real": "{} + 1",
    "date": "{} + 1",
    "timestamp without time zone": "{} + interval '1 hour'",
    "boolean": "NOT {}",
}


def _keys(conn: psycopg.Connection, schema: str, table: str) -> dict[str, Any]:
    """Primary key columns, this table's foreign key columns, and whether it is referenced."""

    def columns(kind: str) -> list[str]:
        rows = conn.execute(
            "SELECT a.attname FROM pg_constraint c "
            "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey) "
            "WHERE c.conrelid = %s::regclass AND c.contype = %s",
            (sql.Identifier(schema, table).as_string(conn), kind),
        ).fetchall()
        return [r[0] for r in rows]

    row = conn.execute(
        "SELECT count(*) FROM pg_constraint WHERE contype = 'f' AND confrelid = %s::regclass",
        (sql.Identifier(schema, table).as_string(conn),),
    ).fetchone()
    return {
        "primary": columns("p"),
        "foreign": set(columns("f")),
        "unique": set(columns("u")),
        "referenced": bool(row and row[0]),
    }


def items(
    conn: psycopg.Connection,
    schema: str,
    tables: Sequence[str],
    columns: dict[str, dict[str, str]],  # table -> column -> type, in table order
    seed: int,
) -> list[Item]:
    """Write statements for the tables a workload reads, weight 1 (rescaled later)."""
    out = []
    for table in sorted(tables):
        keys = _keys(conn, schema, table)
        types = columns[table]
        if len(keys["primary"]) != 1 or types[keys["primary"][0]] not in ("integer", "bigint"):
            continue
        pk = keys["primary"][0]
        name = sql.Identifier(schema, table)
        row = conn.execute(
            sql.SQL("SELECT min({pk}), max({pk}) FROM {t}").format(pk=sql.Identifier(pk), t=name)
        ).fetchone()
        if not row or row[0] is None:
            continue
        low, high = int(row[0]), int(row[1])
        rng = random.Random(f"writes:{seed}:{schema}:{table}")
        ids = sorted(rng.sample(range(low, high + 1), min(BATCH_ROWS, high - low + 1)))
        where = sql.SQL("{} = ANY({})").format(sql.Identifier(pk), sql.Literal(ids))
        others = [c for c in types if c != pk]
        statements = {
            "insert": sql.SQL(
                "INSERT INTO {t} ({cols}) SELECT {pk} + {shift}, {rest} FROM {t} WHERE {w}"
            ).format(
                t=name,
                cols=sql.SQL(", ").join(sql.Identifier(c) for c in [pk, *others]),
                pk=sql.Identifier(pk),
                shift=sql.Literal(high),
                rest=sql.SQL(", ").join(sql.Identifier(c) for c in others),
                w=where,
            ),
        }
        changeable = [
            c for c in others if types[c] in CHANGES and c not in keys["foreign"] | keys["unique"]
        ]
        if changeable:
            column = rng.choice(changeable)
            statements["update"] = sql.SQL("UPDATE {t} SET {c} = {change} WHERE {w}").format(
                t=name,
                c=sql.Identifier(column),
                change=sql.SQL(CHANGES[types[column]]).format(sql.Identifier(column)),
                w=where,
            )
        if not keys["referenced"]:
            statements["delete"] = sql.SQL("DELETE FROM {t} WHERE {w}").format(t=name, w=where)
        for kind, statement in statements.items():
            out.append(Item(f"{schema}.{table}.{kind}", "write", statement.as_string(conn), 1.0))
    return out


def timed(conn: psycopg.Connection, statement: str) -> tuple[float, ...]:
    """Warm-up and measured runs of one write, each undone by a savepoint. Needs a pass."""
    timings = []
    for run in range(runner.WARMUP_RUNS + runner.MEASURED_RUNS):
        conn.execute("SAVEPOINT write_run")
        started = time.perf_counter()
        conn.execute(statement)
        elapsed = (time.perf_counter() - started) * 1000
        conn.execute("ROLLBACK TO SAVEPOINT write_run")
        if run >= runner.WARMUP_RUNS:
            timings.append(elapsed)
    return tuple(timings)
