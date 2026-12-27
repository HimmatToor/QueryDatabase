"""Generate SELECT workloads for any loaded schema from catalog metadata and sampled rows.

Works from information_schema, pg_stats and a foreign-key list, so the same code
serves synthetic schemas, TPC-H, JOB and Stack Exchange. Parameter values come from
sampled rows (TABLESAMPLE ... REPEATABLE, so reruns match), giving a wide spread of
selectivities: some queries need an index, many do not.
"""

import json
import random
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

from querydatabase.analyzer.sql import SqlError, extract_features
from querydatabase.catalog import load_catalog

SAMPLE_ROWS = 300
CATEGORY_MAX_DISTINCT = 200
NUMERIC_TYPES = {"integer", "bigint", "smallint", "numeric", "double precision", "real"}
TIME_TYPES = {"date", "timestamp without time zone", "timestamp with time zone"}


@dataclass(frozen=True)
class ForeignKey:
    table: str
    column: str
    ref_table: str
    ref_column: str


@dataclass(frozen=True)
class ColumnMeta:
    name: str
    type: str
    distinct: float
    null_frac: float
    key: str | None = None  # "pk" or "fk"


@dataclass
class TableMeta:
    name: str
    rows: float
    columns: dict[str, ColumnMeta]
    sample: list[dict[str, Any]]

    def by_class(self, kind: str, exclude: frozenset[str] = frozenset()) -> list[ColumnMeta]:
        """Non-key columns of a class; keys get their own query shapes."""
        return [
            c
            for c in self.columns.values()
            if classify(c) == kind and c.name not in exclude and c.key is None
        ]

    def foreign_keys(self, exclude: frozenset[str] = frozenset()) -> list[ColumnMeta]:
        return [c for c in self.columns.values() if c.key == "fk" and c.name not in exclude]


@dataclass(frozen=True)
class GeneratedQuery:
    query_id: str
    schema: str
    shape: str
    sql: str


def classify(column: ColumnMeta) -> str:
    """category | range | code | bool | other, from type and distinct count."""
    if column.type == "boolean":
        return "bool"
    if column.distinct and column.distinct <= CATEGORY_MAX_DISTINCT:
        return "category"
    if column.type in NUMERIC_TYPES or column.type in TIME_TYPES:
        return "range"
    if column.type in {"text", "character varying", "character"}:
        return "code"
    return "other"


def catalog_foreign_keys(conn: psycopg.Connection, schema: str) -> list[ForeignKey]:
    rows = conn.execute(
        "SELECT tc.relname, a.attname, rc.relname, ra.attname "
        "FROM pg_constraint k "
        "JOIN pg_class tc ON tc.oid = k.conrelid JOIN pg_class rc ON rc.oid = k.confrelid "
        "JOIN pg_namespace n ON n.oid = tc.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1] "
        "JOIN pg_attribute ra ON ra.attrelid = k.confrelid AND ra.attnum = k.confkey[1] "
        "WHERE k.contype = 'f' AND n.nspname = %s AND cardinality(k.conkey) = 1",
        (schema,),
    ).fetchall()
    return [ForeignKey(*row) for row in rows]


def primary_keys(conn: psycopg.Connection, schema: str) -> set[tuple[str, str]]:
    rows = conn.execute(
        "SELECT t.relname, a.attname FROM pg_index i "
        "JOIN pg_class t ON t.oid = i.indrelid JOIN pg_namespace n ON n.oid = t.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY (i.indkey) "
        "WHERE i.indisprimary AND n.nspname = %s",
        (schema,),
    ).fetchall()
    return {(t, c) for t, c in rows}


def load_meta(
    conn: psycopg.Connection, schema: str, seed: int, fks: Sequence[ForeignKey]
) -> dict[str, TableMeta]:
    catalog = load_catalog(conn, schema)
    keys = {pk: "pk" for pk in primary_keys(conn, schema)} | {
        (k.table, k.column): "fk" for k in fks
    }
    stats = {
        (t, c): (n, nf)
        for t, c, n, nf in conn.execute(
            "SELECT tablename, attname, n_distinct, null_frac FROM pg_stats WHERE schemaname = %s",
            (schema,),
        ).fetchall()
    }
    tables = {}
    for table, columns in catalog.items():
        row = conn.execute(
            "SELECT c.reltuples FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = %s AND c.relname = %s",
            (schema, table),
        ).fetchone()
        rows = max(float(row[0]) if row else 0.0, 1.0)
        metas = {}
        for name, data_type in columns.items():
            n, null_frac = stats.get((table, name), (0.0, 0.0))
            distinct = n if n >= 0 else -n * rows
            metas[name] = ColumnMeta(
                name, data_type, float(distinct), float(null_frac), keys.get((table, name))
            )
        percent = min(100.0, 100.0 * 4 * SAMPLE_ROWS / rows)
        cur = conn.execute(
            sql.SQL("SELECT * FROM {} TABLESAMPLE SYSTEM ({}) REPEATABLE ({}) LIMIT {}").format(
                sql.Identifier(schema, table),
                sql.Literal(percent),
                sql.Literal(seed),
                sql.Literal(SAMPLE_ROWS),
            )
        )
        names = [d.name for d in cur.description or []]
        sample = [dict(zip(names, r, strict=True)) for r in cur.fetchall()]
        tables[table] = TableMeta(table, rows, metas, sample)
    return tables


class _Writer:
    """Builds one query; literals are rendered by psycopg, identifiers are catalog names."""

    def __init__(self, conn: psycopg.Connection, rng: random.Random) -> None:
        self.conn = conn
        self.rng = rng

    def literal(self, value: Any) -> str:
        return sql.Literal(value).as_string(self.conn)

    def value(self, table: TableMeta, column: str) -> Any | None:
        values = [r[column] for r in table.sample if r.get(column) is not None]
        return self.rng.choice(values) if values else None

    def projection(self, table: TableMeta, alias: str) -> str:
        if self.rng.random() < 0.3:
            return "count(*)"
        names = list(table.columns)
        picked = self.rng.sample(names, min(len(names), self.rng.randint(1, 4)))
        return ", ".join(f"{alias}.{c}" for c in picked)

    def equality(self, table: TableMeta, alias: str, column: ColumnMeta) -> str | None:
        value = self.value(table, column.name)
        return None if value is None else f"{alias}.{column.name} = {self.literal(value)}"

    def range(self, table: TableMeta, alias: str, column: ColumnMeta) -> str | None:
        a, b = self.value(table, column.name), self.value(table, column.name)
        if a is None or b is None:
            return None
        low, high = sorted([a, b])
        if self.rng.random() < 0.5 or low == high:
            op = self.rng.choice([">", ">=", "<", "<="])
            return f"{alias}.{column.name} {op} {self.literal(low if op in ('>', '>=') else high)}"
        return f"{alias}.{column.name} BETWEEN {self.literal(low)} AND {self.literal(high)}"

    def filter(
        self, table: TableMeta, alias: str, exclude: frozenset[str] = frozenset()
    ) -> tuple[str, str] | None:
        """(column, predicate) on a non-primary-key column, or None."""
        options: list[tuple[ColumnMeta, Callable[[TableMeta, str, ColumnMeta], str | None]]] = []
        equality_columns = (
            table.by_class("category", exclude)
            + table.by_class("bool", exclude)
            + table.by_class("code", exclude)
            + table.foreign_keys(exclude)
        )
        options += [(c, self.equality) for c in equality_columns]
        options += [(c, self.range) for c in table.by_class("range", exclude)]
        self.rng.shuffle(options)
        for column, make in options:
            if (predicate := make(table, alias, column)) is not None:
                return column.name, predicate
        return None

    def filters(self, table: TableMeta, alias: str, count: int) -> list[str]:
        used: set[str] = set()
        predicates = []
        for _ in range(count):
            if (found := self.filter(table, alias, frozenset(used))) is not None:
                used.add(found[0])
                predicates.append(found[1])
        return predicates


def _shapes(
    w: _Writer, tables: dict[str, TableMeta], fks: Sequence[ForeignKey]
) -> dict[str, Callable[[], str | None]]:
    rng = w.rng
    names = sorted(tables)
    big = [t for t in names if tables[t].rows >= 1000] or names

    def pick() -> TableMeta:
        return tables[rng.choice(big)]

    def single(conditions: int) -> str | None:
        t = pick()
        predicates = w.filters(t, "t0", conditions)
        if not predicates:
            return None
        return f"SELECT {w.projection(t, 't0')} FROM {t.name} t0 WHERE {' AND '.join(predicates)}"

    def in_list() -> str | None:
        t = pick()
        cols = t.by_class("category") + t.foreign_keys()
        if not cols:
            return None
        c = rng.choice(cols)
        values = {v for _ in range(rng.randint(2, 5)) if (v := w.value(t, c.name)) is not None}
        if not values:
            return None
        rendered = ", ".join(w.literal(v) for v in sorted(values))
        return f"SELECT {w.projection(t, 't0')} FROM {t.name} t0 WHERE t0.{c.name} IN ({rendered})"

    def top_n() -> str | None:
        t = pick()
        found = w.filter(t, "t0")
        if found is None:
            return None
        order = [c for c in t.by_class("range") if c.name != found[0]]
        if not order:
            return None
        o = rng.choice(order)
        direction = rng.choice(["ASC", "DESC"])
        limit = rng.choice([10, 20, 50, 100])
        projection = w.projection(t, "t0").replace("count(*)", f"t0.{o.name}")
        return (
            f"SELECT {projection} FROM {t.name} t0 WHERE {found[1]} "
            f"ORDER BY t0.{o.name} {direction} LIMIT {limit}"
        )

    def aggregate() -> str | None:
        t = pick()
        groups = t.by_class("category") + t.foreign_keys()
        measures = [c for c in t.by_class("range") if c.type in NUMERIC_TYPES]
        if not groups:
            return None
        g = rng.choice(groups)
        found = w.filter(t, "t0", frozenset({g.name}))
        total = f", sum(t0.{rng.choice(measures).name})" if measures else ""
        where = f" WHERE {found[1]}" if found and rng.random() < 0.8 else ""
        return f"SELECT t0.{g.name}, count(*){total} FROM {t.name} t0{where} GROUP BY t0.{g.name}"

    def join(hops: int) -> str | None:
        if not fks:
            return None
        chain = [rng.choice(fks)]
        for _ in range(hops - 1):
            following = [k for k in fks if k.table == chain[-1].ref_table]
            if not following:
                break
            chain.append(rng.choice(following))
        aliases = {chain[0].table: "t0"}
        joins = []
        for i, k in enumerate(chain, start=1):
            if k.ref_table in aliases:
                return None
            aliases[k.ref_table] = f"t{i}"
            joins.append(
                f"JOIN {k.ref_table} t{i} ON t{i}.{k.ref_column} = {aliases[k.table]}.{k.column}"
            )
        join_columns = {k.column for k in chain}
        predicates = []
        for table, alias in aliases.items():
            if rng.random() < 0.6:
                exclude = frozenset(join_columns) if alias == "t0" else frozenset()
                if (found := w.filter(tables[table], alias, exclude)) is not None:
                    predicates.append(found[1])
        if not predicates:
            return None
        start = tables[chain[0].table]
        return (
            f"SELECT {w.projection(start, 't0')} FROM {start.name} t0 {' '.join(joins)} "
            f"WHERE {' AND '.join(predicates)}"
        )

    def exists() -> str | None:
        if not fks:
            return None
        k = rng.choice(fks)
        parent, child = tables[k.ref_table], tables[k.table]
        inner = w.filter(child, "c", frozenset({k.column}))
        if inner is None:
            return None
        outer = w.filter(parent, "p")
        where = f"{outer[1]} AND " if outer and rng.random() < 0.7 else ""
        negate = "NOT " if rng.random() < 0.2 else ""
        return (
            f"SELECT {w.projection(parent, 'p')} FROM {parent.name} p WHERE {where}{negate}EXISTS "
            f"(SELECT 1 FROM {child.name} c WHERE c.{k.column} = p.{k.ref_column} AND {inner[1]})"
        )

    def null_check() -> str | None:
        t = pick()
        nullable = [c for c in t.columns.values() if 0.0 < c.null_frac < 1.0 and c.key is None]
        if not nullable:
            return None
        c = rng.choice(nullable)
        extra = w.filter(t, "t0", frozenset({c.name}))
        negate = "NOT " if rng.random() < 0.5 else ""
        tail = f" AND {extra[1]}" if extra else ""
        return (
            f"SELECT {w.projection(t, 't0')} FROM {t.name} t0 "
            f"WHERE t0.{c.name} IS {negate}NULL{tail}"
        )

    def like_prefix() -> str | None:
        t = pick()
        codes = t.by_class("code")
        if not codes:
            return None
        c = rng.choice(codes)
        value = w.value(t, c.name)
        if not isinstance(value, str) or len(value) < 3:
            return None
        prefix = value[: rng.randint(1, 3)].replace("%", "").replace("_", "")
        return (
            f"SELECT {w.projection(t, 't0')} FROM {t.name} t0 "
            f"WHERE t0.{c.name} LIKE {w.literal(prefix + '%')}"
        )

    return {
        "point": lambda: single(1),
        "conjunction": lambda: single(rng.randint(2, 3)),
        "in_list": in_list,
        "top_n": top_n,
        "aggregate": aggregate,
        "join": lambda: join(1),
        "join_chain": lambda: join(rng.randint(2, 3)),
        "exists": exists,
        "null_check": null_check,
        "like_prefix": like_prefix,
    }


SHAPE_WEIGHTS = {
    "point": 3,
    "conjunction": 3,
    "in_list": 1,
    "top_n": 2,
    "aggregate": 2,
    "join": 3,
    "join_chain": 2,
    "exists": 1,
    "null_check": 1,
    "like_prefix": 1,
}


def generate(
    conn: psycopg.Connection,
    schema: str,
    count: int,
    seed: int,
    foreign_keys: Sequence[ForeignKey] | None = None,
) -> list[GeneratedQuery]:
    """`count` distinct queries that parse and resolve against the schema."""
    conn.execute("SELECT set_config('search_path', %s, false)", (schema,))
    fks = list(foreign_keys) if foreign_keys is not None else catalog_foreign_keys(conn, schema)
    tables = load_meta(conn, schema, seed, fks)
    catalog = load_catalog(conn, schema)
    rng = random.Random(f"{schema}:{seed}")
    shapes = _shapes(_Writer(conn, rng), tables, fks)
    names, weights = zip(*SHAPE_WEIGHTS.items(), strict=True)

    queries: list[GeneratedQuery] = []
    seen: set[str] = set()
    for _ in range(count * 20):
        if len(queries) == count:
            break
        shape = rng.choices(names, weights)[0]
        text = shapes[shape]()
        if text is None or text in seen:
            continue
        try:
            extract_features(text, catalog, schema)
        except SqlError:
            continue
        seen.add(text)
        queries.append(GeneratedQuery(f"{schema}-{len(queries):04d}", schema, shape, text))
    return queries


def save(queries: list[GeneratedQuery], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(asdict(q)) + "\n" for q in queries))


def read(path: Path) -> list[GeneratedQuery]:
    return [GeneratedQuery(**json.loads(line)) for line in path.read_text().splitlines() if line]
