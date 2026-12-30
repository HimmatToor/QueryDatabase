"""Dexter (github.com/ankane/dexter) as a baseline, run from its official image.

One `docker run --rm` per query, as qp_runner (read-only), without --create, so it only
reports HypoPG-backed suggestions and never builds an index. Results are cached per query
in JSONL, so a run resumes where it stopped.
"""

import os
import re
import subprocess
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import psycopg
from pydantic import ValidationError

from querydatabase.contracts import IndexCandidate
from querydatabase.datagen.label import append_record, read_records

IMAGE = (
    "ankane/dexter:v0.6.3@sha256:c62e6631074e680a5e713aebc644527dd96f7379107c2df164823bdaf07f045a"
)
NETWORK = "querydatabase_default"  # docker compose network; reaches the sandbox by name
HOST, PORT = "sandbox-db", "5432"
TIMEOUT_S = 120
FOUND = re.compile(r"^Index found: (\w+)\.(\w+) \(([\w, ]+)\)$", re.MULTILINE)


def parse(output: str) -> list[IndexCandidate]:
    """Suggestions from Dexter's output, in its order. Dexter does not suggest INCLUDE."""
    found = []
    for schema, table, columns in FOUND.findall(output):
        # Dexter's suggestions are not rule output; "rule" just marks them as non-LLM.
        found.append(
            IndexCandidate(
                schema_name=schema,
                table=table,
                columns=tuple(c.strip() for c in columns.split(",")),
                source="rule",
            )
        )
    return found


def command(runner_dsn: str, schema: str, sql: str) -> tuple[list[str], dict[str, str]]:
    info = psycopg.conninfo.conninfo_to_dict(runner_dsn)
    env = {"PGPASSWORD": str(info.get("password", ""))}
    args = ["docker", "run", "--rm", "--network", NETWORK, "-e", "PGPASSWORD"]
    args += ["-e", f"PGOPTIONS=-c search_path={schema},public", IMAGE]
    args += ["-h", HOST, "-p", PORT, "-U", str(info["user"]), "-d", str(info["dbname"])]
    return [*args, "-s", sql], env


def suggest(runner_dsn: str, schema: str, query_id: str, sql: str) -> dict[str, Any]:
    args, env = command(runner_dsn, schema, sql)
    started = time.monotonic()
    result: dict[str, Any] = {"query_id": query_id, "schema": schema, "image": IMAGE}
    try:
        done = subprocess.run(
            args, env=env | _path(), capture_output=True, text=True, timeout=TIMEOUT_S
        )
    except subprocess.TimeoutExpired:
        return result | {"status": "timeout", "indexes": [], "seconds": TIMEOUT_S}
    seconds = time.monotonic() - started
    if done.returncode != 0:
        error = (done.stderr or done.stdout).strip().splitlines()[:1]
        return result | {"status": "error", "error": error, "indexes": [], "seconds": seconds}
    try:
        indexes = [c.model_dump(mode="json") for c in parse(done.stdout)]
    except ValidationError as exc:
        return result | {"status": "error", "error": [str(exc)[:300]], "indexes": []}
    return result | {"status": "ok", "indexes": indexes, "seconds": seconds}


def _path() -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}


def run(runner_dsn: str, records: Sequence[dict[str, Any]], out: Path) -> Iterator[dict[str, Any]]:
    """Suggestions for every record without an ok result in `out`. Yields each new result.

    The last line per query wins, so rerunning retries earlier failures.
    """
    done = {r["query_id"] for r in read_records(out) if r["status"] == "ok"}
    for record in records:
        if record["query_id"] in done:
            continue
        result = suggest(runner_dsn, record["schema"], record["query_id"], record["sql"])
        if result["status"] != "ok":  # one retry: connection timeouts are transient
            result = suggest(runner_dsn, record["schema"], record["query_id"], record["sql"])
        append_record(out, result)
        yield result
