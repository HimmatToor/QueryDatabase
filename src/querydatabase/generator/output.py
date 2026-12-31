"""The generator's constrained JSON output: schema, parsing and validation.

Model text never reaches the database. It is parsed into IndexCandidate contracts and
checked against the table statistics; DDL is only ever rendered from those.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from querydatabase.contracts import MAX_KEY_COLUMNS, IndexCandidate

MAX_INDEXES = 3
MAX_INCLUDE = 3

JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "indexes": {
            "type": "array",
            "maxItems": MAX_INDEXES,
            "items": {
                "type": "object",
                "properties": {
                    "table": {"type": "string"},
                    "columns": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": MAX_KEY_COLUMNS,
                    },
                    "include": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": MAX_INCLUDE,
                    },
                },
                "required": ["table", "columns", "include"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["indexes"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Parsed:
    candidates: list[IndexCandidate]
    valid: bool  # JSON parsed and every table and column exists
    error: str | None = None


def target(index: Mapping[str, Any] | None) -> str:
    """The fine-tuning target: the measured best helpful index, or an empty list."""
    indexes = (
        []
        if index is None
        else [
            {
                "table": index["table"],
                "columns": list(index["columns"]),
                "include": list(index["include"]),
            }
        ]
    )
    return json.dumps({"indexes": indexes})


def parse(text: str, schema_name: str, tables: Mapping[str, Any]) -> Parsed:
    """Valid candidates from model output. Any problem marks the output invalid, and the
    entries that do validate are still kept."""
    try:
        data = json.loads(text)
        entries = data["indexes"]
        if not isinstance(entries, list):
            raise TypeError("indexes is not a list")
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        return Parsed([], False, f"unparseable: {exc}")

    found: list[IndexCandidate] = []
    errors = []
    for entry in entries[:MAX_INDEXES]:
        try:
            candidate = IndexCandidate(
                schema_name=schema_name,
                table=entry["table"],
                columns=tuple(entry["columns"]),
                include=tuple(entry.get("include", [])),
                source="llm",
            )
        except (ValidationError, KeyError, TypeError) as exc:
            errors.append(f"invalid entry: {str(exc).splitlines()[0]}")
            continue
        stats = tables.get(candidate.table)
        if stats is None:
            errors.append(f"unknown table {candidate.table}")
            continue
        unknown = [c for c in (*candidate.columns, *candidate.include) if c not in stats["columns"]]
        if unknown:
            errors.append(f"unknown columns on {candidate.table}: {', '.join(unknown)}")
            continue
        if candidate.key not in {c.key for c in found}:
            found.append(candidate)
    if len(entries) > MAX_INDEXES:
        errors.append(f"more than {MAX_INDEXES} indexes")
    return Parsed(found, not errors, "; ".join(errors) or None)
