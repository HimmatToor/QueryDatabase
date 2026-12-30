"""HypoPG estimates for generator candidates that labelling never estimated.

The ranker needs the same features for model candidates as for rule candidates, and the
cost ratio comes from HypoPG. EXPLAIN only (hypothetical indexes, read-only role); these are
estimates, never reported as speedups. Resumable, one line per query.
"""

from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import psycopg

from querydatabase.candidates.validator import estimate
from querydatabase.contracts import IndexCandidate
from querydatabase.datagen.label import append_record, read_records
from querydatabase.eval.metrics import key


def new_candidates(
    record: Mapping[str, Any], prediction: Mapping[str, Any]
) -> list[IndexCandidate]:
    known = {key(c["candidate"]) for c in record["candidates"]}
    found = [IndexCandidate.model_validate(c) for c in prediction["candidates"]]
    return [c for c in found if c.key not in known]


def estimate_new(
    runner_dsn: str,
    records: Sequence[dict[str, Any]],
    predictions: Mapping[str, Mapping[str, Any]],
    out: Path,
) -> Iterator[dict[str, Any]]:
    done = {r["query_id"] for r in read_records(out)}
    with psycopg.connect(runner_dsn, autocommit=True) as conn:
        for r in records:
            prediction = predictions.get(r["query_id"])
            if prediction is None or r["query_id"] in done:
                continue
            conn.execute("SELECT set_config('search_path', %s, false)", (r["schema"],))
            todo = new_candidates(r, prediction)
            entries = [
                {
                    "candidate": e.candidate.model_dump(mode="json"),
                    "origin": "llm",
                    "estimated_cost_ratio": e.cost_ratio,
                    "used_in_hypothetical_plan": e.used,
                    "measured_because": None,
                }
                for e in (estimate(conn, r["sql"], todo) if todo else [])
            ]
            line = {"query_id": r["query_id"], "entries": entries}
            append_record(out, line)
            yield line
