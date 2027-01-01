"""API behaviour without a database: served from the committed site export."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from querydatabase.api.limits import RateLimiter
from querydatabase.api.main import ApiConfig, create_app
from querydatabase.config import Settings

DATA = Path(__file__).parents[2] / "web" / "public" / "data"
# Nothing listens on port 1, so any database access fails fast instead of hanging.
OFFLINE = Settings(
    app_dsn="host=127.0.0.1 port=1 connect_timeout=1",
    sandbox_admin_dsn="host=127.0.0.1 port=1 connect_timeout=1",
    sandbox_ddl_dsn="host=127.0.0.1 port=1 connect_timeout=1",
    sandbox_runner_dsn="host=127.0.0.1 port=1 connect_timeout=1",
)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(ApiConfig(data_dir=DATA), OFFLINE))


def first_query(client: TestClient) -> dict[str, str]:
    database = client.get("/databases").json()[0]
    return {"database_id": database["id"], "query_id": database["queries"][0]}


def test_health_reports_public_mode_without_a_sandbox(client: TestClient) -> None:
    body = client.get("/health").json()
    assert body == {
        "status": "ok",
        "mode": "public",
        "sandbox": False,
        "live_inference": False,
        "benchmarks": False,
    }


def test_databases_and_their_featured_queries(client: TestClient) -> None:
    databases = client.get("/databases").json()
    assert {d["dataset"] for d in databases} == {"synthetic", "job", "stackexchange"}
    found = client.get(f"/databases/{databases[0]['id']}/queries").json()
    assert [q["id"] for q in found["queries"]] == databases[0]["queries"]
    assert client.get("/databases/nope/queries").status_code == 404


def test_analyze_and_recommend_serve_precomputed_results(client: TestClient) -> None:
    ref = first_query(client)
    analysis = client.post("/analyze", json=ref).json()
    assert analysis["source"] == "precomputed" and analysis["plan"]["root"]["node_type"]
    advice = client.post("/recommend", json=ref).json()
    assert advice["source"] == "precomputed" and len(advice["picks"]) <= 3
    assert client.post("/analyze", json=ref | {"query_id": "nope"}).status_code == 404


def test_sql_text_is_rejected_everywhere(client: TestClient) -> None:
    ref = first_query(client)
    assert client.post("/analyze", json=ref | {"sql": "SELECT 1"}).status_code == 422
    item = {"sql": "DELETE FROM t", "kind": "write", "weight": 1.0}
    body = {"database_id": "syn_logistics", "items": [item]}
    response = client.post("/workloads/optimize", json=body)
    assert response.status_code == 422


def test_optimize_rejects_items_outside_the_workload(client: TestClient) -> None:
    body = {
        "database_id": "syn_logistics",
        "items": [{"query_id": "not-a-read", "kind": "read", "weight": 1.0}],
    }
    assert client.post("/workloads/optimize", json=body).status_code == 422


def test_benchmarks_and_jobs_are_local_mode_only(client: TestClient) -> None:
    ref = first_query(client)
    candidate = {
        "schema_name": ref["database_id"],
        "table": "t",
        "columns": ["a"],
        "source": "rule",
    }
    assert client.post("/benchmarks", json=ref | {"candidate": candidate}).status_code == 403
    assert client.get("/jobs/1").status_code == 403


def test_posts_are_rate_limited() -> None:
    limited = TestClient(create_app(ApiConfig(data_dir=DATA, posts_per_minute=2), OFFLINE))
    ref = first_query(limited)
    codes = [limited.post("/recommend", json=ref).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert limited.get("/databases").status_code == 200  # reads are not limited


def test_rate_limiter_window_slides() -> None:
    now = [0.0]
    limiter = RateLimiter(1, clock=lambda: now[0])
    assert limiter.allow("a") and not limiter.allow("a") and limiter.allow("b")
    now[0] = 60.0
    assert limiter.allow("a")
