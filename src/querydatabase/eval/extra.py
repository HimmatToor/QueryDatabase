"""Measure picks that labelling never measured (`eval --measure-missing`).

Same protocol and sandbox as labelling, one query at a time under the benchmark lock.
A schema whose environment differs from its labels is refused, since timings from a
different environment are not comparable. Appends one line per measurement (resumable).

environment_id includes pg_class.reltuples, and the ANALYZE in every candidate pass
updates it in place (a rollback does not undo it), so for tables too large for ANALYZE
to count exactly the id drifts while the data stays the same. The check therefore
rebuilds the id with the row estimates saved when the schema was labelled
(<schema>.tables.json) and requires an exact match: same Postgres, settings, host and
relation sizes in pages.
"""

import copy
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


def with_row_estimates(details: dict[str, Any], rows: Mapping[str, float]) -> dict[str, Any]:
    """Environment details with each relation's reltuples replaced from `rows`."""
    out = copy.deepcopy(details)
    for relation in out["dataset"]["relations"]:
        if relation[0] in rows:
            relation[1] = int(rows[relation[0]])
    return out


def labelling_rows(
    conn: psycopg.Connection, schema: str, tables: Mapping[str, Any]
) -> dict[str, float]:
    """Row estimates at labelling time, for each table and (via its table) each index."""
    indexes = conn.execute(
        "SELECT i.relname, t.relname FROM pg_index x "
        "JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid "
        "JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = %s",
        (schema,),
    ).fetchall()
    rows = {name: float(stats["rows"]) for name, stats in tables.items()}
    return rows | {index: rows[table] for index, table in indexes if table in rows}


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
    labels_dir: Path,
) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """Measure each query's missing picks with shared baselines; yields (query_id, rows)."""
    by_schema: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        if r["query_id"] in todo:
            by_schema.setdefault(r["schema"], []).append(r)
    with psycopg.connect(ddl_dsn, autocommit=True) as conn, sandbox.benchmark_lock(conn):
        for schema, rows in sorted(by_schema.items()):
            conn.execute("SELECT set_config('search_path', %s, false)", (schema,))
            details = sandbox.environment(conn, schema)
            tables = json.loads((labels_dir / f"{schema}.tables.json").read_text())
            then = sandbox.environment_id(
                with_row_estimates(details, labelling_rows(conn, schema, tables))
            )
            labelled = {r["environment_id"] for r in rows}
            if labelled != {then}:
                raise EnvironmentChanged(
                    f"{schema}: labels were measured in {sorted(labelled)}, the sandbox now "
                    f"matches {then}; extra timings would not be comparable"
                )
            env_id = sandbox.environment_id(details)
            for r in rows:
                measurements = runner.measure(
                    conn, r["query_id"], r["sql"], todo[r["query_id"]], env_id, r["seed"], noise
                )
                lines = [m.model_dump(mode="json") for m in measurements]
                for line in lines:
                    append_record(out, line)
                yield r["query_id"], lines
