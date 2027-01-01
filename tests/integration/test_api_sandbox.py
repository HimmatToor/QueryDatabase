"""The job queue on the app database, and the API's live paths on the sandbox."""

from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from querydatabase.api.main import ApiConfig, create_app
from querydatabase.config import Settings
from querydatabase.optimizer import run
from querydatabase.worker import queue

DATA = Path(__file__).parents[2] / "web" / "public" / "data"


@pytest.fixture
def app_conn(settings: Settings) -> Iterator[psycopg.Connection]:
    """An app-database connection whose jobs table lives in a throwaway schema."""
    with psycopg.connect(settings.app_dsn, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS test_queue CASCADE")
        conn.execute("CREATE SCHEMA test_queue")
        conn.execute("SET search_path = test_queue")
        try:
            yield conn
        finally:
            conn.execute("DROP SCHEMA test_queue CASCADE")


def test_a_job_is_claimed_once_and_interrupted_jobs_are_requeued(
    app_conn: psycopg.Connection,
) -> None:
    queue.ensure_schema(app_conn)
    first = queue.enqueue(app_conn, "benchmark", {"n": 1})
    second = queue.enqueue(app_conn, "benchmark", {"n": 2})
    claimed = queue.claim(app_conn)
    assert claimed is not None and claimed["id"] == first and claimed["status"] == "running"
    queue.finish(app_conn, first, result={"ok": True})
    assert queue.get(app_conn, first)["status"] == "done"  # type: ignore[index]

    again = queue.claim(app_conn)
    assert again is not None and again["id"] == second
    assert queue.claim(app_conn) is None
    assert queue.requeue_running(app_conn) == 1  # the worker died mid-job
    assert queue.claim(app_conn)["id"] == second  # type: ignore[index]
    queue.finish(app_conn, second, error="boom")
    job = queue.get(app_conn, second)
    assert job is not None and (job["status"], job["error"]) == ("failed", "boom")


def test_local_mode_analyzes_a_preset_query_live(settings: Settings) -> None:
    client = TestClient(create_app(ApiConfig(mode="local", data_dir=DATA), settings))
    assert client.get("/health").json()["sandbox"] is True
    database = next(d for d in client.get("/databases").json() if d["dataset"] == "synthetic")
    ref = {"database_id": database["id"], "query_id": database["queries"][0]}
    body = client.post("/analyze", json=ref).json()
    assert body["source"] == "live" and body["plan"]["analyzed"] is True


@pytest.mark.skipif(
    not (run.STATE_DIR / "test" / "syn_logistics.json").exists(),
    reason="needs the local workload experiment state",
)
def test_optimize_predicts_a_set_within_the_budget(settings: Settings) -> None:
    client = TestClient(create_app(ApiConfig(data_dir=DATA), settings))
    workload = run.load_state(run.state_path("test", "syn_logistics"))
    items = [{"query_id": r["id"], "kind": "read", "weight": 1.0} for r in workload["reads"]]
    unlimited = client.post(
        "/workloads/optimize", json={"database_id": "syn_logistics", "items": items}
    ).json()
    assert unlimited["source"] == "predicted" and unlimited["set"]
    assert unlimited["predicted_write_added_ms"] == 0.0  # no writes in this workload
    budget = unlimited["bytes"] // 2
    limited = client.post(
        "/workloads/optimize",
        json={"database_id": "syn_logistics", "items": items, "storage_budget_bytes": budget},
    ).json()
    assert limited["bytes"] <= budget
