"""The preset databases, queries and workloads the API serves: the site's exported data.

Only these IDs are addressable, in both modes, so every query the server runs is one
of the labelled dataset queries, looked up here by ID.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from querydatabase.export.models import DatabaseView, QuerySet, QueryView, WorkloadView
from querydatabase.optimizer import run


@dataclass(frozen=True)
class Store:
    databases: dict[str, DatabaseView]
    queries: dict[tuple[str, str], QueryView]
    workloads: dict[str, WorkloadView]

    @classmethod
    def load(cls, data_dir: Path) -> "Store":
        databases = TypeAdapter(list[DatabaseView]).validate_json(
            (data_dir / "databases.json").read_text()
        )
        queries: dict[tuple[str, str], QueryView] = {}
        for path in sorted((data_dir / "queries").glob("*.json")):
            found = QuerySet.model_validate_json(path.read_text())
            queries |= {(found.database_id, q.id): q for q in found.queries}
        workloads = {}
        for path in sorted((data_dir / "workloads").glob("*.json")):
            view = WorkloadView.model_validate_json(path.read_text())
            workloads[view.database_id] = view
        return cls({d.id: d for d in databases}, queries, workloads)

    def query_set(self, database_id: str) -> QuerySet | None:
        if database_id not in self.databases:
            return None
        ids = self.databases[database_id].queries
        return QuerySet(
            database_id=database_id, queries=[self.queries[database_id, q] for q in ids]
        )


def optimizer_state(view: WorkloadView, state_dir: Path = run.STATE_DIR) -> dict[str, Any] | None:
    """The workload experiment behind a view (baseline timings, write costs), if present."""
    path = state_dir / view.split / f"{view.database_id}.json"
    if not path.exists():
        return None
    state: dict[str, Any] = json.loads(path.read_text())
    return state
