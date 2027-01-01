"""Job queue in the app database: a table claimed with FOR UPDATE SKIP LOCKED (SPEC 3).

A worker claims the oldest queued job in one statement, so two workers never take the
same job. A job left `running` by a worker that died is requeued when a worker starts.
"""

from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind        text NOT NULL,
    status      text NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued', 'running', 'done', 'failed')),
    request     jsonb NOT NULL,
    result      jsonb,
    error       text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    started_at  timestamptz,
    finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS jobs_queued ON jobs (id) WHERE status = 'queued';
"""

COLUMNS = "id, kind, status, request, result, error"


def ensure_schema(conn: psycopg.Connection) -> None:
    conn.execute(SCHEMA)


def enqueue(conn: psycopg.Connection, kind: str, request: dict[str, Any]) -> int:
    row = conn.execute(
        "INSERT INTO jobs (kind, request) VALUES (%s, %s) RETURNING id", (kind, Jsonb(request))
    ).fetchone()
    assert row is not None
    return int(row[0])


def get(conn: psycopg.Connection, job_id: int) -> dict[str, Any] | None:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(f"SELECT {COLUMNS} FROM jobs WHERE id = %s", (job_id,)).fetchone()


def claim(conn: psycopg.Connection) -> dict[str, Any] | None:
    """Mark the oldest queued job running and return it, or None if the queue is empty."""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            f"""
            UPDATE jobs SET status = 'running', started_at = now()
            WHERE id = (
                SELECT id FROM jobs WHERE status = 'queued'
                ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1
            )
            RETURNING {COLUMNS}
            """
        ).fetchone()


def finish(
    conn: psycopg.Connection,
    job_id: int,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE jobs SET status = %s, result = %s, error = %s, finished_at = now()
        WHERE id = %s
        """,
        ("failed" if error else "done", Jsonb(result) if result else None, error, job_id),
    )


def requeue_running(conn: psycopg.Connection) -> int:
    """Jobs a dead worker left running go back to the queue (one worker runs at a time)."""
    cur = conn.execute(
        "UPDATE jobs SET status = 'queued', started_at = NULL WHERE status = 'running'"
    )
    return cur.rowcount
