"""Render CREATE INDEX from a validated IndexCandidate. The only place DDL is built.

Identifiers are already restricted by the contract and are quoted again here with
psycopg.sql, so no text from a model or a user is ever spliced into SQL.
"""

import hashlib
import json

from psycopg import sql

from querydatabase.contracts import IndexCandidate

INDEX_PREFIX = "qd_"


def index_name(candidate: IndexCandidate) -> str:
    """Stable name derived from the candidate's identity, e.g. qd_3f9a0c21b7d4."""
    schema, table, columns, include = candidate.key
    identity = json.dumps([schema, table, columns, sorted(include)])
    return INDEX_PREFIX + hashlib.sha256(identity.encode()).hexdigest()[:12]


def create_index(candidate: IndexCandidate) -> sql.Composed:
    statement = sql.SQL("CREATE INDEX {name} ON {table} ({columns})").format(
        name=sql.Identifier(index_name(candidate)),
        table=sql.Identifier(candidate.schema_name, candidate.table),
        columns=sql.SQL(", ").join(sql.Identifier(c) for c in candidate.columns),
    )
    if candidate.include:
        statement += sql.SQL(" INCLUDE ({})").format(
            sql.SQL(", ").join(sql.Identifier(c) for c in candidate.include)
        )
    return statement
