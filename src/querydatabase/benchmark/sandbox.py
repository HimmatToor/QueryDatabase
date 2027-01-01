"""Sandbox session control: one-benchmark lock, environment id, transactional passes.

Every timed pass runs inside a transaction as qp_runner and is rolled back. A
candidate pass first builds its index in that transaction, so the index exists
only for the pass: a rollback, a statement timeout or a crashed client all
remove it, and no cleanup code is needed.
"""

import hashlib
import json
import os
import platform
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import sql

from querydatabase.candidates.ddl import create_index, index_name
from querydatabase.config import SANDBOX_SETTINGS
from querydatabase.contracts import IndexCandidate

LOCK_KEY = 7_302_026  # pg advisory lock id shared by every benchmark process
STATEMENT_TIMEOUT_MS = 30_000
RUNNER_ROLE = "qp_runner"


class BenchmarkLocked(RuntimeError):
    """Another benchmark holds the sandbox lock."""


@contextmanager
def benchmark_lock(conn: psycopg.Connection) -> Iterator[None]:
    """Session advisory lock; Postgres releases it if this client dies."""
    row = conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()
    if not row or not row[0]:
        raise BenchmarkLocked("another benchmark is running; never run two at once")
    try:
        yield
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
        conn.commit()


def environment(conn: psycopg.Connection, schema: str) -> dict[str, Any]:
    """Everything that can change a timing, for environment_id."""

    def scalar(query: str, *params: object) -> Any:
        row = conn.execute(query, params).fetchone()
        return row[0] if row else None

    tables = conn.execute(
        "SELECT c.relname, c.reltuples::bigint, c.relpages FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s AND c.relkind IN ('r', 'i') ORDER BY c.relname",
        (schema,),
    ).fetchall()
    details = {
        "postgres": scalar("SELECT version()"),
        "hypopg": scalar("SELECT extversion FROM pg_extension WHERE extname = 'hypopg'"),
        "settings": {
            name: scalar("SELECT current_setting(%s)", name)
            for name in (*SANDBOX_SETTINGS, "effective_cache_size", "random_page_cost")
        },
        "dataset": {"schema": schema, "relations": [list(t) for t in tables]},
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpus": os.cpu_count(),
        },
        "statement_timeout_ms": STATEMENT_TIMEOUT_MS,
    }
    conn.commit()
    return details


def environment_id(details: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(details, sort_keys=True).encode()).hexdigest()[:16]


@dataclass(frozen=True)
class BuiltIndex:
    name: str
    build_ms: float
    bytes: int


def _as_runner(conn: psycopg.Connection) -> None:
    conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(RUNNER_ROLE)))
    conn.execute(
        sql.SQL("SET LOCAL statement_timeout = {}").format(sql.Literal(STATEMENT_TIMEOUT_MS))
    )


@contextmanager
def baseline_pass(conn: psycopg.Connection) -> Iterator[None]:
    """Run the body as qp_runner in a transaction that is always rolled back."""
    with conn.transaction():
        _as_runner(conn)
        yield
        raise psycopg.Rollback()


@contextmanager
def candidate_pass(conn: psycopg.Connection, candidate: IndexCandidate) -> Iterator[BuiltIndex]:
    """Build the index, ANALYZE, then run the body as qp_runner; always rolled back."""
    name = index_name(candidate)
    with conn.transaction():
        started = time.perf_counter()
        conn.execute(create_index(candidate))
        build_ms = (time.perf_counter() - started) * 1000
        conn.execute(
            sql.SQL("ANALYZE {}").format(sql.Identifier(candidate.schema_name, candidate.table))
        )
        row = conn.execute(
            "SELECT pg_relation_size(%s::regclass)",
            (sql.Identifier(candidate.schema_name, name).as_string(conn),),
        ).fetchone()
        _as_runner(conn)
        yield BuiltIndex(name=name, build_ms=build_ms, bytes=int(row[0]) if row else 0)
        raise psycopg.Rollback()


@contextmanager
def index_set_pass(
    conn: psycopg.Connection, candidates: list[IndexCandidate]
) -> Iterator[list[BuiltIndex]]:
    """Build every index of a set, ANALYZE their tables, run the body as qp_ddl; always
    rolled back. For workload passes, which mix reads (switch to qp_runner with
    `as_runner`) and generated writes."""
    with conn.transaction():
        built = []
        for candidate in candidates:
            name = index_name(candidate)
            started = time.perf_counter()
            conn.execute(create_index(candidate))
            build_ms = (time.perf_counter() - started) * 1000
            row = conn.execute(
                "SELECT pg_relation_size(%s::regclass)",
                (sql.Identifier(candidate.schema_name, name).as_string(conn),),
            ).fetchone()
            built.append(BuiltIndex(name=name, build_ms=build_ms, bytes=int(row[0]) if row else 0))
        for schema, table in sorted({(c.schema_name, c.table) for c in candidates}):
            conn.execute(sql.SQL("ANALYZE {}").format(sql.Identifier(schema, table)))
        conn.execute(
            sql.SQL("SET LOCAL statement_timeout = {}").format(sql.Literal(STATEMENT_TIMEOUT_MS))
        )
        yield built
        raise psycopg.Rollback()


@contextmanager
def as_runner(conn: psycopg.Connection) -> Iterator[None]:
    """Inside a pass: run the body as qp_runner, then switch back to the session role."""
    conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(RUNNER_ROLE)))
    yield
    conn.execute("RESET ROLE")  # skipped on error: the rollback resets the role anyway
