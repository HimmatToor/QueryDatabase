"""Read schema facts from the sandbox catalog: columns, statistics, existing indexes."""

from dataclasses import dataclass

import psycopg

# {table: {column: type}} for one schema.
Catalog = dict[str, dict[str, str]]


@dataclass(frozen=True)
class TableInfo:
    rows: float  # pg_class.reltuples
    distinct: dict[str, float]  # column -> estimated distinct values (from pg_stats)
    indexes: tuple[tuple[str, ...], ...]  # key columns of each existing index, in order


def load_catalog(conn: psycopg.Connection, schema: str) -> Catalog:
    rows = conn.execute(
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = %s ORDER BY table_name, ordinal_position",
        (schema,),
    ).fetchall()
    catalog: Catalog = {}
    for table, column, data_type in rows:
        catalog.setdefault(table, {})[column] = data_type
    return catalog


def load_table_info(conn: psycopg.Connection, schema: str, table: str) -> TableInfo:
    row = conn.execute(
        "SELECT c.reltuples FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s AND c.relname = %s",
        (schema, table),
    ).fetchone()
    if row is None:
        raise ValueError(f"unknown table {schema}.{table}")
    reltuples = max(float(row[0]), 0.0)

    # n_distinct < 0 means a fraction of the row count (e.g. -1 for unique columns).
    distinct = {
        column: n if n >= 0 else -n * reltuples
        for column, n in conn.execute(
            "SELECT attname, n_distinct FROM pg_stats WHERE schemaname = %s AND tablename = %s",
            (schema, table),
        ).fetchall()
    }
    indexes = tuple(
        tuple(columns)
        for (columns,) in conn.execute(
            "SELECT array_agg(a.attname ORDER BY k.ord) "
            "FROM pg_index i "
            "JOIN pg_class t ON t.oid = i.indrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "CROSS JOIN LATERAL unnest(i.indkey[:i.indnkeyatts - 1]) "
            "    WITH ORDINALITY AS k(attnum, ord) "
            "JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.attnum "
            "WHERE n.nspname = %s AND t.relname = %s "
            "GROUP BY i.indexrelid",
            (schema, table),
        ).fetchall()
    )
    return TableInfo(rows=reltuples, distinct=distinct, indexes=indexes)
