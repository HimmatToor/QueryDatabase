"""Label generated queries by measurement. Resumable: one JSONL line per finished query.

Per query: probe (skip if over 10 s), baseline plan and findings, rule candidates
plus seeded random variations, HypoPG estimates for all of them, then measure the
8 best estimates and 2 random others (so labels do not inherit HypoPG's blind
spots). Every measurement is kept, failures included. The label is the measured
best helpful single index, or none.
"""

import json
import os
import random
import time
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg

from querydatabase.analyzer.analyze import explain_with_fallback
from querydatabase.analyzer.detectors import detect
from querydatabase.analyzer.plan import parse_plan
from querydatabase.analyzer.sql import SqlError, extract_features
from querydatabase.benchmark import runner, sandbox
from querydatabase.benchmark.stats import is_helpful
from querydatabase.candidates.rules import rule_candidates
from querydatabase.candidates.validator import Estimate, columns_exist, dedupe, estimate
from querydatabase.catalog import load_catalog, load_table_info
from querydatabase.contracts import IndexCandidate, Measurement, QueryFeatures
from querydatabase.datagen.queries import GeneratedQuery

TOP_BY_HYPOPG = 8
RANDOM_MEASURED = 2
RANDOM_VARIATIONS = 10
PROBE_TIMEOUT_MS = 10_000
FAST_MS = 5.0
FAST_SHARE_CAP = 0.10


# ---------------------------------------------------------------- JSONL storage


def read_records(path: Path) -> list[dict[str, Any]]:
    """Records in the file. A half-written last line (killed mid-write) is cut off."""
    if not path.exists():
        return []
    data = path.read_bytes()
    records, good = [], 0
    for line in data.splitlines(keepends=True):
        if not line.endswith(b"\n"):
            break
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            break
        good += len(line)
    if good != len(data):
        with path.open("r+b") as f:
            f.truncate(good)
    return records


def append_record(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(record, default=str) + "\n")
        f.flush()
        os.fsync(f.fileno())


# ---------------------------------------------------------------- candidates


def random_variations(
    features: QueryFeatures, rng: random.Random, count: int = RANDOM_VARIATIONS
) -> list[IndexCandidate]:
    """Valid but arbitrary indexes over columns the query references."""
    tables = [t for t in features.tables if t.referenced]
    found: list[IndexCandidate] = []
    for _ in range(count * 3):
        if not tables or len(found) == count:
            break
        table = rng.choice(tables)
        pool = list(table.referenced)
        columns = rng.sample(pool, rng.randint(1, min(3, len(pool))))
        rest = [c for c in pool if c not in columns]
        include = (
            rng.sample(rest, min(len(rest), rng.randint(1, 2)))
            if rest and rng.random() < 0.3
            else []
        )
        found.append(
            IndexCandidate(
                schema_name=table.schema_name,
                table=table.table,
                columns=tuple(columns),
                include=tuple(include),
                source="rule",
            )
        )
    return found


def select_for_measurement(
    estimates: list[Estimate], rng: random.Random
) -> list[tuple[Estimate, str]]:
    """Best HypoPG estimates first, then random picks from everything else."""
    promising = sorted((e for e in estimates if e.worth_measuring), key=lambda e: e.cost_ratio)
    chosen = [(e, "hypopg_top") for e in promising[:TOP_BY_HYPOPG]]
    picked = {id(e) for e, _ in chosen}
    rest = [e for e in estimates if id(e) not in picked]
    chosen += [(e, "random") for e in rng.sample(rest, min(RANDOM_MEASURED, len(rest)))]
    return chosen


def best_label(measurements: list[Measurement]) -> dict[str, Any]:
    helpful = [
        m
        for m in measurements
        if m.status == "ok" and is_helpful(m.baseline_ms, m.candidate_ms, m.ci_low or 0.0)
    ]
    if not helpful:
        return {"index": None, "speedup": None, "helpful_count": 0}
    best = max(helpful, key=lambda m: (m.speedup or 0.0, -m.index_bytes))
    return {
        "index": best.candidate.model_dump(mode="json"),
        "speedup": best.speedup,
        "helpful_count": len(helpful),
    }


# ---------------------------------------------------------------- one query


def probe(conn: psycopg.Connection, query: str) -> float | None:
    """One run as qp_runner with a 10 s limit; None if it would take longer."""
    try:
        with sandbox.baseline_pass(conn):
            conn.execute(f"SET LOCAL statement_timeout = {PROBE_TIMEOUT_MS}")
            started = time.perf_counter()
            conn.execute(query).fetchall()
            return (time.perf_counter() - started) * 1000
    except psycopg.errors.QueryCanceled:
        return None


@dataclass
class _Context:
    conn: psycopg.Connection
    schema: str
    split: str
    environment_id: str
    noise: tuple[float, float] | None
    seed: int


def query_seed(base: int, query_id: str) -> int:
    """Per-query seed: the numeric suffix of generated ids, a stable hash for JOB's "1a"."""
    suffix = query_id.rsplit("-", 1)[1]
    return base + (int(suffix) if suffix.isdigit() else zlib.crc32(suffix.encode()))


def label_query(ctx: _Context, query: GeneratedQuery, allow_fast: bool) -> dict[str, Any]:
    started = time.monotonic()
    seed = query_seed(ctx.seed, query.query_id)
    rng = random.Random(seed)
    record: dict[str, Any] = {
        "query_id": query.query_id,
        "schema": query.schema,
        "split": ctx.split,
        "shape": query.shape,
        "sql": query.sql,
        "seed": seed,
        "environment_id": ctx.environment_id,
    }

    probe_ms = probe(ctx.conn, query.sql)
    record["probe_ms"] = probe_ms
    if probe_ms is None:
        return record | {"status": "skipped_slow", "seconds": time.monotonic() - started}
    record["fast"] = probe_ms < FAST_MS
    if record["fast"] and not allow_fast:
        return record | {"status": "skipped_fast", "seconds": time.monotonic() - started}

    catalog = load_catalog(ctx.conn, ctx.schema)
    features = extract_features(query.sql, catalog, ctx.schema)
    with sandbox.baseline_pass(ctx.conn):
        explain, timed_out = explain_with_fallback(ctx.conn, query.sql)
    plan = parse_plan(explain)

    tables = {t.table: load_table_info(ctx.conn, ctx.schema, t.table) for t in features.tables}
    rules = rule_candidates(features, tables)
    rule_keys = {c.key for c in rules}
    variations = [c for c in random_variations(features, rng) if c.key not in rule_keys]
    origin = {c.key: "rule" for c in rules} | {c.key: "random" for c in variations}
    candidates = [c for c in dedupe([*rules, *variations]) if columns_exist(c, catalog)]
    estimates = estimate(ctx.conn, query.sql, candidates)
    chosen = select_for_measurement(estimates, rng)
    measurements = runner.measure(
        ctx.conn,
        query.query_id,
        query.sql,
        [e.candidate for e, _ in chosen],
        ctx.environment_id,
        seed,
        ctx.noise,
    )
    why = {e.candidate.key: reason for e, reason in chosen}

    return record | {
        "status": "labelled",
        "features": features.model_dump(mode="json"),
        "plan": explain,
        "plan_timed_out": timed_out,
        "findings": [f.model_dump(mode="json") for f in detect(plan)],
        "candidates": [
            {
                "candidate": e.candidate.model_dump(mode="json"),
                "origin": origin.get(e.candidate.key, "rule"),
                "estimated_cost_ratio": e.cost_ratio,
                "used_in_hypothetical_plan": e.used,
                "measured_because": why.get(e.candidate.key),
            }
            for e in estimates
        ],
        "measurements": [m.model_dump(mode="json") for m in measurements],
        "label": best_label(measurements),
        "seconds": time.monotonic() - started,
    }


# ---------------------------------------------------------------- one schema


def table_stats(conn: psycopg.Connection, schema: str) -> dict[str, Any]:
    """Statistics the generator sees as input: rows, per-column stats, indexes."""
    stats: dict[str, Any] = {}
    for table, columns in load_catalog(conn, schema).items():
        info = load_table_info(conn, schema, table)
        rows = conn.execute(
            "SELECT attname, null_frac, n_distinct, correlation FROM pg_stats "
            "WHERE schemaname = %s AND tablename = %s",
            (schema, table),
        ).fetchall()
        per_column = {name: {"null_frac": nf, "correlation": corr} for name, nf, _, corr in rows}
        stats[table] = {
            "rows": info.rows,
            "columns": {
                name: {"type": data_type, "distinct": info.distinct.get(name)}
                | per_column.get(name, {})
                for name, data_type in columns.items()
            },
            "indexes": [list(i) for i in info.indexes],
        }
    return stats


def label_schema(
    ddl_dsn: str,
    schema: str,
    split: str,
    queries: list[GeneratedQuery],
    out: Path,
    *,
    seed: int,
    noise: tuple[float, float] | None,
    limit: int | None = None,
) -> Iterator[dict[str, Any]]:
    """Label queries not yet in `out`, until `limit` records exist. Yields new records."""
    out.parent.mkdir(parents=True, exist_ok=True)
    done = read_records(out)
    finished = {r["query_id"] for r in done}
    labelled = sum(r["status"] == "labelled" for r in done)
    fast = sum(r["status"] == "labelled" and r.get("fast", False) for r in done)
    target = min(limit or len(queries), len(queries))
    todo = [q for q in queries if q.query_id not in finished][: max(target - len(done), 0)]

    with psycopg.connect(ddl_dsn, autocommit=True) as conn, sandbox.benchmark_lock(conn):
        conn.execute("SELECT set_config('search_path', %s, false)", (schema,))
        stats_path = out.with_suffix(".tables.json")
        if not stats_path.exists():
            stats_path.write_text(json.dumps(table_stats(conn, schema), indent=1, default=str))
        env_id = sandbox.environment_id(sandbox.environment(conn, schema))
        ctx = _Context(conn, schema, split, env_id, noise, seed)
        for query in todo:
            allow_fast = fast < FAST_SHARE_CAP * (labelled + 1)
            try:
                record = label_query(ctx, query, allow_fast)
            except (SqlError, psycopg.Error) as exc:
                record = {
                    "query_id": query.query_id,
                    "schema": schema,
                    "split": split,
                    "status": "error",
                    "error": str(exc).strip().splitlines()[0][:300],
                }
            append_record(out, record)
            done.append(record)
            if record["status"] == "labelled":
                labelled += 1
                fast += bool(record.get("fast"))
            yield record
