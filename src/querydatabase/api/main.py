"""The HTTP API (SPEC section 11). One process; benchmarks go to the worker via the queue.

Modes:
- public: preset IDs only, precomputed analysis and measurements, benchmarks disabled.
  Live inference (the advisor on CPU) is optional, off by default.
- local: as public, plus live analysis on the sandbox and queued benchmarks.

Every request names preset databases, queries and workload items by ID; the server
looks the SQL up itself, so no client text is ever executed.
"""

import json
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any, Literal

import psycopg
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from querydatabase.analyzer.analyze import analyze_sql
from querydatabase.api.limits import RateLimiter
from querydatabase.api.schemas import (
    AnalyzeResponse,
    BenchmarkRequest,
    EstimateView,
    Health,
    JobCreated,
    JobView,
    OptimizeRequest,
    OptimizeResponse,
    QueryRef,
    RecommendResponse,
)
from querydatabase.api.store import Store, optimizer_state
from querydatabase.config import Settings
from querydatabase.export.models import DatabaseView, QuerySet, QueryView
from querydatabase.optimizer import run, solve
from querydatabase.worker import queue

CALIBRATION = Path("results/phase6/calibration.json")


@dataclass(frozen=True)
class ApiConfig:
    mode: Literal["public", "local"] = "public"
    data_dir: Path = Path("web/public/data")
    cors_origins: tuple[str, ...] = ()
    live_inference: bool = False
    posts_per_minute: int = 30
    calibration: Path = CALIBRATION
    state_dir: Path = run.STATE_DIR

    @classmethod
    def from_env(cls) -> "ApiConfig":
        env = os.environ.get
        mode = env("QD_MODE", "public")
        if mode not in ("public", "local"):
            raise ValueError("QD_MODE must be public or local")
        return cls(
            mode=mode,  # type: ignore[arg-type]
            data_dir=Path(env("QD_DATA_DIR", "web/public/data")),
            cors_origins=tuple(o for o in env("QD_CORS_ORIGINS", "").split(",") if o),
            live_inference=env("QD_LIVE_INFERENCE", "0") == "1",
            posts_per_minute=int(env("QD_POSTS_PER_MINUTE", "30")),
        )


@dataclass
class _Live:
    """The advisor, loaded on first use and run one request at a time (CPU bound)."""

    advisor: Any = None
    lock: Lock = field(default_factory=Lock)


def sandbox_up(dsn: str) -> bool:
    try:
        with psycopg.connect(dsn, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except psycopg.Error:
        return False


def create_app(config: ApiConfig, settings: Settings) -> FastAPI:
    store = Store.load(config.data_dir)
    limiter = RateLimiter(config.posts_per_minute)
    live = _Live()
    app = FastAPI(
        title="QueryDatabase API",
        summary="PostgreSQL index advice, measured. Requests name preset IDs; never SQL.",
        version="1.0.0",
    )
    if config.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(config.cors_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type"],
        )

    @app.middleware("http")
    async def rate_limit(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        client = request.client.host if request.client else "unknown"
        if request.method == "POST" and not limiter.allow(client):
            return JSONResponse({"detail": "rate limit exceeded"}, status_code=429)
        return await call_next(request)

    def query(ref: QueryRef) -> QueryView:
        found = store.queries.get((ref.database_id, ref.query_id))
        if found is None:
            raise HTTPException(404, "unknown database or query")
        return found

    def local_only() -> None:
        if config.mode != "local":
            raise HTTPException(403, "available in local mode only")

    @app.get("/health")
    def health() -> Health:
        return Health(
            status="ok",
            mode=config.mode,
            sandbox=sandbox_up(settings.sandbox_runner_dsn),
            live_inference=config.live_inference,
            benchmarks=config.mode == "local",
        )

    @app.get("/databases")
    def databases() -> list[DatabaseView]:
        return list(store.databases.values())

    @app.get("/databases/{database_id}/queries")
    def queries(database_id: str) -> QuerySet:
        found = store.query_set(database_id)
        if found is None:
            raise HTTPException(404, "unknown database")
        return found

    @app.post("/analyze")
    def analyze(ref: QueryRef) -> AnalyzeResponse:
        q = query(ref)
        if config.mode == "local":
            try:
                result = analyze_sql(settings.sandbox_runner_dsn, q.sql, ref.database_id)
            except psycopg.OperationalError as exc:
                raise HTTPException(503, "sandbox unavailable") from exc
            return AnalyzeResponse(
                source="live",
                plan=result.plan,
                findings=list(result.findings),
                timed_out=result.timed_out,
            )
        return AnalyzeResponse(source="precomputed", plan=q.plan, findings=q.findings)

    @app.post("/recommend")
    def recommend(ref: QueryRef) -> RecommendResponse:
        q = query(ref)
        if not config.live_inference:
            ranked = {c.recommended_rank: c for c in q.candidates if c.recommended_rank}
            picks = [ranked[r] for r in sorted(ranked)]
            return RecommendResponse(
                source="precomputed",
                picks=[c.index for c in picks],
                estimates=[
                    EstimateView(
                        index=c.index,
                        estimated_cost_ratio=c.estimated_cost_ratio,
                        used_in_hypothetical_plan=c.used_in_hypothetical_plan,
                    )
                    for c in q.candidates
                ],
            )
        from querydatabase.advisor import Advisor, Config

        with live.lock:
            if live.advisor is None:
                live.advisor = Advisor(Config.load())
            try:
                with psycopg.connect(settings.sandbox_runner_dsn, autocommit=True) as conn:
                    advice = live.advisor.advise(conn, q.sql, ref.database_id)
            except psycopg.OperationalError as exc:
                raise HTTPException(503, "sandbox unavailable") from exc
        return RecommendResponse(
            source="live",
            picks=advice.picks,
            estimates=[
                EstimateView(
                    index=e.candidate,
                    estimated_cost_ratio=e.cost_ratio,
                    used_in_hypothetical_plan=e.used,
                )
                for e in advice.estimates
            ],
            seconds=advice.seconds,
        )

    @app.post("/benchmarks", status_code=202)
    def benchmarks(body: BenchmarkRequest) -> JobCreated:
        local_only()
        query(body)
        if body.candidate.schema_name != body.database_id:
            raise HTTPException(422, "the candidate must be on the query's database")
        with psycopg.connect(settings.app_dsn, autocommit=True) as conn:
            queue.ensure_schema(conn)
            job_id = queue.enqueue(conn, "benchmark", body.model_dump(mode="json"))
        return JobCreated(job_id=job_id)

    @app.get("/jobs/{job_id}")
    def job(job_id: int) -> JobView:
        local_only()
        with psycopg.connect(settings.app_dsn, autocommit=True) as conn:
            queue.ensure_schema(conn)
            row = queue.get(conn, job_id)
        if row is None:
            raise HTTPException(404, "unknown job")
        return JobView.model_validate(row)

    @app.post("/workloads/optimize")
    def optimize(body: OptimizeRequest) -> OptimizeResponse:
        view = store.workloads.get(body.database_id)
        if view is None:
            raise HTTPException(404, "no workload for this database")
        kinds = {i.id: i.kind for i in [*view.reads, *view.writes]}
        weights: dict[str, float] = {}
        for item in body.items:
            assert item.query_id is not None  # OptimizeRequest rejects sql
            if kinds.get(item.query_id) != item.kind:
                raise HTTPException(422, f"unknown {item.kind} item {item.query_id}")
            weights[item.query_id] = weights.get(item.query_id, 0.0) + item.weight
        state = optimizer_state(view, config.state_dir)
        if state is None:
            raise HTTPException(503, "workload experiment data is not available here")
        exponent = json.loads(config.calibration.read_text())["train"]["exponent"]
        try:
            with psycopg.connect(settings.sandbox_runner_dsn, autocommit=True) as conn:
                run.search_path(conn, body.database_id)
                p = run.weighted_problem(state, run.read_costs(conn, state, exponent), weights)
                chosen = solve.greedy(p, body.storage_budget_bytes)
                predicted = {
                    "predicted_net_ms": solve.objective(p, chosen),
                    "predicted_read_saved_ms": solve.read_saving(p, chosen),
                }
        except psycopg.OperationalError as exc:
            raise HTTPException(503, "sandbox unavailable") from exc
        return OptimizeResponse(
            source="predicted",
            set=sorted(chosen),
            indexes=[view.indexes[i].index for i in sorted(chosen)],
            bytes=sum(p.bytes[i] for i in chosen),
            predicted_write_added_ms=sum(p.write_ms[i] for i in chosen),
            **predicted,
        )

    return app


def app_from_env() -> FastAPI:
    """Entry point for `uvicorn --factory querydatabase.api.main:app_from_env`."""
    return create_app(ApiConfig.from_env(), Settings.from_env())
