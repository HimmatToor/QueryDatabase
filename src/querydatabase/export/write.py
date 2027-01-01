"""Write the site's data directory and the JSON schema its TypeScript types come from.

data/databases.json          DatabaseView[]
data/queries/<database>.json QuerySet
data/workloads/<database>.json WorkloadView
data/results.json            Results
"""

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import psycopg
from pydantic import BaseModel, RootModel
from pydantic.json_schema import models_json_schema

from querydatabase.eval import data
from querydatabase.export import playground, workloads
from querydatabase.export.models import DatabaseView, QuerySet, Results, WorkloadView
from querydatabase.optimizer import run

RESULTS = Path("results/phase6")
METHODS = (
    "advisor",
    "ranker",
    "generator_finetuned_q4",
    "gated_strict_base_q4",
    "hypopg_cost_tuned",
    "hypopg_cost",
    "dexter",
    "rules_only",
    "random_measured",
    "no_index",
)


class Databases(RootModel[list[DatabaseView]]):
    pass


def _load(path: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(path.read_text())
    return loaded


def _commit() -> str:
    return subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def results(split: str) -> Results:
    names = {
        "report": RESULTS / f"{split}_report.json",
        "validation": RESULTS / "validation_report.json",
        "workloads_validation": RESULTS / "validation_workloads.json",
        "workloads_test": RESULTS / f"{split}_workloads.json",
        "latency": RESULTS / "latency.json",
        "calibration": RESULTS / "calibration.json",
    }
    loaded = {k: _load(p) for k, p in names.items()}
    report = loaded["report"]
    workload_keys = ("schemas", "settings", "methods", "greedy_vs_exact", "prediction")
    return Results(
        commit=_commit(),
        sources=[str(p) for p in names.values()],
        data={
            "split": split,
            "queries": report["queries"],
            "budget": report["budget"],
            "methods": {m: report["methods"][m] for m in METHODS if m in report["methods"]},
            "comparisons": report["comparisons"],
            "comparisons_by_dataset": report["comparisons_by_dataset"],
            "generators": report["generators"],
            "validation_advisor": loaded["validation"]["methods"]["advisor"]["all"],
            "workloads": {
                "validation": {k: loaded["workloads_validation"][k] for k in workload_keys},
                split: {k: loaded["workloads_test"][k] for k in workload_keys},
            },
            "latency": loaded["latency"]["summary"],
            "calibration": loaded["calibration"],
        },
    )


def _dump(path: Path, model: BaseModel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(model.model_dump_json() + "\n")


def _clear(directory: Path) -> None:
    for old in directory.glob("*.json"):
        old.unlink()


def write(out: Path, split: str, seed: int, runner_dsn: str, log: Any = print) -> None:
    records = data.load(split)
    databases, sets = playground.export(records, split, seed)
    _dump(out / "databases.json", Databases(databases))
    _clear(out / "queries")
    for s in sets:
        _dump(out / "queries" / f"{s.database_id}.json", s)
        log(f"queries/{s.database_id}.json: {len(s.queries)} queries")

    summary = _load(RESULTS / f"{split}_workloads.json")
    exponent = _load(RESULTS / "calibration.json")["train"]["exponent"]
    _clear(out / "workloads")
    with psycopg.connect(runner_dsn, autocommit=True) as conn:
        for schema in summary["schemas"]:
            state = run.load_state(run.state_path(split, schema))
            run.search_path(conn, schema)  # dataset queries name tables without a schema
            view = workloads.export(conn, state, summary, exponent)
            _dump(out / "workloads" / f"{schema}.json", view)
            log(f"workloads/{schema}.json: {len(view.grid)} grid points")

    _dump(out / "results.json", results(split))
    log(f"wrote {out}")


def schema(models: Sequence[type[BaseModel]] = ()) -> str:
    """JSON schema of the exported files and the API's response bodies."""
    from querydatabase.api import schemas as api

    models = models or (
        Databases,
        QuerySet,
        WorkloadView,
        Results,
        api.Health,
        api.AnalyzeResponse,
        api.RecommendResponse,
        api.JobCreated,
        api.JobView,
        api.OptimizeResponse,
    )
    _, defs = models_json_schema([(m, "serialization") for m in models])
    return json.dumps(defs, indent=2) + "\n"
