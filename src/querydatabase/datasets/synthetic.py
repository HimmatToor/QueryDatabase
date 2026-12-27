"""Load a generated synthetic schema into the sandbox (one Postgres schema per spec)."""

import json
import time
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

from querydatabase.datagen.schemas import Schema, Table

_TYPES = {
    "int": "integer",
    "bigint": "bigint",
    "numeric": "numeric(14, 2)",
    "text": "text",
    "date": "date",
    "timestamp": "timestamp",
    "bool": "boolean",
}


def create_table_sql(schema: Schema, table: Table) -> sql.Composed:
    # Column expressions come from our own generator, never from user or model input.
    columns = sql.SQL(", ").join(
        sql.SQL("({})::{} AS {}").format(
            sql.SQL(c.sql),
            sql.SQL(_TYPES[c.kind]),
            sql.Identifier(c.name),
        )
        for c in table.columns
    )
    return sql.SQL("CREATE TABLE {} AS SELECT {} FROM generate_series(1, {}) AS g").format(
        sql.Identifier(schema.name, table.name), columns, sql.Literal(table.rows)
    )


def load(dsn: str, schema: Schema, manifest_dir: Path | None = None) -> dict[str, Any]:
    """Replace the schema with freshly generated data. Returns the manifest."""
    started = time.monotonic()
    ident = sql.Identifier(schema.name)
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(ident))
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(ident))
        for table in schema.tables:
            name = sql.Identifier(schema.name, table.name)
            conn.execute(create_table_sql(schema, table))
            conn.execute(sql.SQL("ALTER TABLE {} ADD PRIMARY KEY (id)").format(name))
        for table in schema.tables:
            name = sql.Identifier(schema.name, table.name)
            for column in table.columns:
                if column.references:
                    conn.execute(
                        sql.SQL("ALTER TABLE {} ADD FOREIGN KEY ({}) REFERENCES {} (id)").format(
                            name,
                            sql.Identifier(column.name),
                            sql.Identifier(schema.name, column.references),
                        )
                    )
            for columns in table.indexes:
                conn.execute(
                    sql.SQL("CREATE INDEX ON {} ({})").format(
                        name, sql.SQL(", ").join(sql.Identifier(c) for c in columns)
                    )
                )
            conn.execute(sql.SQL("VACUUM ANALYZE {}").format(name))
        row = conn.execute(
            "SELECT sum(pg_total_relation_size(c.oid)) FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = %s AND c.relkind = 'r'",
            (schema.name,),
        ).fetchone()

    manifest = {
        "dataset": "synthetic",
        "schema": schema.name,
        "domain": schema.domain,
        "seed": schema.seed,
        "tables": {t.name: t.rows for t in schema.tables},
        "existing_indexes": {t.name: [list(i) for i in t.indexes] for t in schema.tables},
        "bytes": int(row[0]) if row and row[0] else 0,
        "load_seconds": round(time.monotonic() - started, 1),
    }
    if manifest_dir is not None:
        manifest_dir.mkdir(parents=True, exist_ok=True)
        (manifest_dir / f"{schema.name}.manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n"
        )
    return manifest
