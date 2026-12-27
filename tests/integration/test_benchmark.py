"""Benchmark engine against the live sandbox (needs `make load`)."""

import os
import signal
import subprocess
import sys
import time

import psycopg
import pytest

from querydatabase.benchmark import sandbox
from querydatabase.benchmark.stats import is_helpful
from querydatabase.candidates.ddl import INDEX_PREFIX, index_name
from querydatabase.config import Settings
from querydatabase.contracts import IndexCandidate
from querydatabase.pipeline import benchmark

STATUS = IndexCandidate(schema_name="fixtures", table="orders", columns=("status",), source="rule")

# Child process: build an index inside a candidate pass, report, then hang until killed.
CHILD = """
import sys, time, psycopg
from querydatabase.benchmark import sandbox
from querydatabase.config import Settings
from querydatabase.contracts import IndexCandidate
c = IndexCandidate(schema_name="fixtures", table="orders", columns=("status",), source="rule")
with psycopg.connect(Settings.from_env().sandbox_ddl_dsn, autocommit=True) as conn:
    with sandbox.candidate_pass(conn, c):
        print(conn.info.backend_pid, flush=True)
        time.sleep(600)
"""


def qd_index_count(conn: psycopg.Connection) -> int:
    row = conn.execute(
        "SELECT count(*) FROM pg_class WHERE relkind = 'i' AND relname LIKE %s",
        (INDEX_PREFIX.replace("_", "\\_") + "%",),
    ).fetchone()
    return int(row[0]) if row else -1


def test_killed_benchmark_leaves_no_index(settings: Settings) -> None:
    child = subprocess.Popen([sys.executable, "-c", CHILD], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout is not None
        backend_pid = int(child.stdout.readline())  # the index now exists in an open transaction
        with psycopg.connect(settings.sandbox_admin_dsn, autocommit=True) as admin:
            row = admin.execute(
                "SELECT state FROM pg_stat_activity WHERE pid = %s", (backend_pid,)
            ).fetchone()
            assert row is not None and row[0].startswith("idle in transaction")

            os.kill(child.pid, signal.SIGKILL)
            child.wait(timeout=10)

            deadline = time.monotonic() + 15
            while admin.execute(
                "SELECT 1 FROM pg_stat_activity WHERE pid = %s", (backend_pid,)
            ).fetchone():
                assert time.monotonic() < deadline, "backend did not exit after client crash"
                time.sleep(0.2)
            assert qd_index_count(admin) == 0
            assert admin.execute(
                "SELECT to_regclass(%s)", (f"fixtures.{index_name(STATUS)}",)
            ).fetchone() == (None,)
    finally:
        if child.poll() is None:
            child.kill()


def test_second_benchmark_is_refused(settings: Settings) -> None:
    with (
        psycopg.connect(settings.sandbox_ddl_dsn, autocommit=True) as first,
        psycopg.connect(settings.sandbox_ddl_dsn, autocommit=True) as second,
        sandbox.benchmark_lock(first),
        pytest.raises(sandbox.BenchmarkLocked),
        sandbox.benchmark_lock(second),
    ):
        pass


def test_timed_queries_cannot_write(ddl_conn: psycopg.Connection) -> None:
    ddl_conn.autocommit = True
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        sandbox.candidate_pass(ddl_conn, STATUS),
    ):
        ddl_conn.execute("DELETE FROM fixtures.orders WHERE id = 1")
    assert qd_index_count(ddl_conn) == 0


def test_benchmark_finds_and_proves_index(settings: Settings) -> None:
    sql = "SELECT * FROM orders WHERE customer_id = 42"
    run = benchmark(settings.sandbox_ddl_dsn, "it_seq_scan", sql, "fixtures", top=1, seed=3)
    [m] = run.measurements
    assert m.candidate.columns == ("customer_id",)
    assert m.status == "ok" and m.index_used
    assert is_helpful(m.baseline_ms, m.candidate_ms, m.ci_low or 0.0)
    with psycopg.connect(settings.sandbox_admin_dsn) as admin:
        assert qd_index_count(admin) == 0
