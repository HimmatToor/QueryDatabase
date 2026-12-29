"""Measure picks that labelling never measured (`eval --measure-missing`).

Same protocol and sandbox as labelling, one query at a time under the benchmark lock.
A schema whose environment_id differs from its labels is refused, since timings from a
different environment are not comparable. Appends one line per measurement (resumable).
"""

import json
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import psycopg

from querydatabase.benchmark import runner, sandbox
from querydatabase.contracts import IndexCandidate
from querydatabase.datagen.label import append_record, read_records
from querydatabase.eval.metrics import key


class EnvironmentChanged(RuntimeError):
    pass


def missing(
    records: Sequence[dict[str, Any]], picks: Mapping[str, Any], extra: Path
) -> dict[str, list[IndexCandidate]]:
    """Per query, the picks with no measurement from labelling or an earlier extra run."""
    done = {(m["query_id"], key(m["candidate"])) for m in read_records(extra)}
    out = {}
    for r in records:
        measured = {key(m["candidate"]) for m in r["measurements"]}
        todo = [
            c
            for c in (IndexCandidate.model_validate(p) for p in picks[r["query_id"]]["picks"])
            if c.key not in measured and (r["query_id"], c.key) not in done
        ]
        if todo:
            out[r["query_id"]] = todo
    return out


def load_picks(path: Path) -> dict[str, Any]:
    picks: dict[str, Any] = json.loads(path.read_text())
    return picks


def measure_missing(
    ddl_dsn: str,
    records: Sequence[dict[str, Any]],
    todo: Mapping[str, list[IndexCandidate]],
    out: Path,
    noise: tuple[float, float] | None,
) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """Measure each query's missing picks with shared baselines; yields (query_id, rows)."""
    by_schema: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        if r["query_id"] in todo:
            by_schema.setdefault(r["schema"], []).append(r)
    with psycopg.connect(ddl_dsn, autocommit=True) as conn, sandbox.benchmark_lock(conn):
        for schema, rows in sorted(by_schema.items()):
            conn.execute("SELECT set_config('search_path', %s, false)", (schema,))
            env_id = sandbox.environment_id(sandbox.environment(conn, schema))
            labelled = {r["environment_id"] for r in rows}
            if labelled != {env_id}:
                raise EnvironmentChanged(
                    f"{schema}: labels were measured in {sorted(labelled)}, sandbox is now "
                    f"{env_id}; extra timings would not be comparable"
                )
            for r in rows:
                measurements = runner.measure(
                    conn, r["query_id"], r["sql"], todo[r["query_id"]], env_id, r["seed"], noise
                )
                lines = [m.model_dump(mode="json") for m in measurements]
                for line in lines:
                    append_record(out, line)
                yield r["query_id"], lines
