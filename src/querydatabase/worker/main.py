"""Run queued jobs one at a time. The only job kind is `benchmark`: measure one index
candidate for one preset query with the full protocol (SPEC section 6).

The query's SQL is looked up by ID in the store; the index DDL is rendered from the
validated candidate. The sandbox benchmark lock guarantees one benchmark at a time even
if a CLI benchmark is started alongside.
"""

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psycopg

from querydatabase.api.store import Store
from querydatabase.benchmark import noise, runner, sandbox
from querydatabase.candidates.validator import columns_exist
from querydatabase.catalog import load_catalog
from querydatabase.config import Settings
from querydatabase.contracts import IndexCandidate
from querydatabase.export.playground import measured_view
from querydatabase.optimizer import run
from querydatabase.worker import queue

NOISE_PROFILE = Path("results/noise_profile.json")
POLL_SECONDS = 1.0


class JobError(ValueError):
    """A job request that cannot run; stored as the job's error."""


def benchmark(ddl_dsn: str, store: Store, request: dict[str, Any], seed: int) -> dict[str, Any]:
    database_id, query_id = request["database_id"], request["query_id"]
    query = store.queries.get((database_id, query_id))
    if query is None:
        raise JobError(f"unknown query {database_id}/{query_id}")
    candidate = IndexCandidate.model_validate(request["candidate"])
    if candidate.schema_name != database_id:
        raise JobError("the candidate must be on the query's database")
    profile = noise.load(NOISE_PROFILE)
    model = (float(profile["absolute_ms"]), float(profile["relative"])) if profile else None
    with psycopg.connect(ddl_dsn, autocommit=True) as conn, sandbox.benchmark_lock(conn):
        if not columns_exist(candidate, load_catalog(conn, database_id)):
            raise JobError("the candidate names columns the table does not have")
        run.search_path(conn, database_id)
        env_id = sandbox.environment_id(sandbox.environment(conn, database_id))
        [measurement] = runner.measure(conn, query_id, query.sql, [candidate], env_id, seed, model)
    return measured_view(measurement.model_dump(mode="json")).model_dump(mode="json")


HANDLERS: dict[str, Callable[[str, Store, dict[str, Any], int], dict[str, Any]]] = {
    "benchmark": benchmark,
}


def work(
    settings: Settings,
    store: Store,
    seed: int,
    once: bool = False,
    log: Callable[[str], None] = print,
) -> None:
    with psycopg.connect(settings.app_dsn, autocommit=True) as app:
        queue.ensure_schema(app)
        if requeued := queue.requeue_running(app):
            log(f"requeued {requeued} interrupted job(s)")
        while True:
            job = queue.claim(app)
            if job is None:
                if once:
                    return
                time.sleep(POLL_SECONDS)
                continue
            log(f"job {job['id']} {job['kind']} started")
            try:
                result = HANDLERS[job["kind"]](
                    settings.sandbox_ddl_dsn, store, job["request"], seed
                )
            except (JobError, sandbox.BenchmarkLocked, psycopg.Error) as exc:
                queue.finish(app, job["id"], error=str(exc))
                log(f"job {job['id']} failed: {exc}")
            else:
                queue.finish(app, job["id"], result=result)
                log(f"job {job['id']} done")
