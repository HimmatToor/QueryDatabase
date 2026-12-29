"""Ranker features for one (query, candidate) pair, computed offline from a labelled record
and its schema's table statistics. No schema, table or column identifiers (SPEC section 8).
"""

import math
from collections.abc import Mapping, Sequence
from typing import Any

from querydatabase.analyzer.plan import parse_plan
from querydatabase.contracts import PlanNode

# Rough on-disk bytes per value, for the index size estimate (labelled as an estimate).
TYPE_BYTES = {
    "smallint": 2,
    "integer": 4,
    "bigint": 8,
    "boolean": 1,
    "date": 4,
    "timestamp without time zone": 8,
    "numeric": 10,
}
OTHER_TYPE_BYTES = 16  # text, varchar, char: short codes and names in these schemas
INDEX_TUPLE_OVERHEAD = 16  # item pointer and tuple header

NAMES = (
    "hypopg_cost_ratio",
    "hypopg_used",
    "hypopg_rank",  # 0 = lowest estimated cost among used candidates
    "hypopg_ratio_above_best",
    "log_table_rows",
    "leading_selectivity",  # 1 / distinct values of the leading column
    "leading_null_frac",
    "leading_abs_correlation",
    "leading_is_equality",
    "leading_is_range",
    "leading_is_join",
    "leading_is_sort",  # GROUP BY or ORDER BY column
    "equality_prefix",  # leading key columns with equality predicates
    "equality_then_range",  # key order follows equality, then range, then the rest
    "predicate_coverage",  # share of the table's filter columns in the key
    "key_columns",
    "include_columns",
    "covers_query",  # every referenced column of the table is in the index
    "leading_already_indexed",
    "log_estimated_index_bytes",
    "table_plan_share",  # the table's scans' share of exclusive plan time
    "table_seq_scanned",
    "log_rows_removed_by_filter",
    "log_probe_ms",
    "query_tables",
    "from_rules",
)


def _number(value: float | None) -> float:
    return math.nan if value is None else float(value)


def _scan_nodes(root: PlanNode, table: str) -> list[PlanNode]:
    return [n for n in root.walk() if n.relation == table]


def _role_order_ok(roles: Sequence[str]) -> bool:
    rank = {"equality": 0, "range": 1, "other": 2}
    values = [rank[r] for r in roles]
    return values == sorted(values) and values.count(1) <= 1


def query_context(record: Mapping[str, Any]) -> dict[str, Any]:
    """Per-query values shared by all its candidates."""
    plan = parse_plan(record["plan"]).root
    total = sum(n.exclusive_ms or 0.0 for n in plan.walk())
    used = sorted(
        c["estimated_cost_ratio"] for c in record["candidates"] if c["used_in_hypothetical_plan"]
    )
    return {"plan": plan, "plan_ms": total, "used_ratios": used}


def vector(
    record: Mapping[str, Any],
    entry: Mapping[str, Any],
    tables: Mapping[str, Any],
    context: Mapping[str, Any],
) -> list[float]:
    """Feature values in NAMES order. NaN marks a missing statistic."""
    candidate = entry["candidate"]
    table = candidate["table"]
    key, include = candidate["columns"], candidate["include"]
    stats = tables.get(table, {"rows": 0.0, "columns": {}, "indexes": []})
    usage: Mapping[str, Any] = next(
        (t for t in record["features"]["tables"] if t["table"] == table),
        {k: [] for k in ("equality", "range", "join", "group_by", "order_by", "referenced")},
    )
    rows = max(float(stats["rows"] or 0.0), 0.0)
    lead = key[0]
    lead_stats = stats["columns"].get(lead, {})
    distinct = lead_stats.get("distinct")

    roles = [
        "equality" if c in usage["equality"] else "range" if c in usage["range"] else "other"
        for c in key
    ]
    prefix = next((i for i, r in enumerate(roles) if r != "equality"), len(roles))
    filters = set(usage["equality"]) | set(usage["range"])

    ratio = entry["estimated_cost_ratio"]
    used = entry["used_in_hypothetical_plan"]
    ratios = context["used_ratios"]
    rank = sum(r < ratio for r in ratios) if used else len(ratios)

    width = sum(
        TYPE_BYTES.get(stats["columns"].get(c, {}).get("type", ""), OTHER_TYPE_BYTES)
        for c in (*key, *include)
    )
    nodes = _scan_nodes(context["plan"], table)
    table_ms = sum(n.exclusive_ms or 0.0 for n in nodes)
    removed = sum((n.rows_removed_by_filter or 0.0) * (n.actual_loops or 1.0) for n in nodes)

    def flag(value: bool) -> float:
        return 1.0 if value else 0.0

    values = [
        ratio,
        flag(used),
        float(rank),
        ratio - ratios[0] if used and ratios else math.nan,
        math.log1p(rows),
        1.0 / distinct if distinct else math.nan,
        _number(lead_stats.get("null_frac")),
        abs(_number(lead_stats.get("correlation"))),
        flag(lead in usage["equality"]),
        flag(lead in usage["range"]),
        flag(lead in usage["join"]),
        flag(lead in usage["group_by"] or lead in usage["order_by"]),
        float(prefix),
        flag(_role_order_ok(roles)),
        len(filters & set(key)) / len(filters) if filters else math.nan,
        float(len(key)),
        float(len(include)),
        flag(set(usage["referenced"]) <= set(key) | set(include)),
        flag(any(i and i[0] == lead for i in stats["indexes"])),
        math.log1p(rows * (width + INDEX_TUPLE_OVERHEAD)),
        table_ms / context["plan_ms"] if context["plan_ms"] else math.nan,
        flag(any(n.node_type == "Seq Scan" for n in nodes)),
        math.log1p(removed),
        math.log1p(record["probe_ms"]),
        float(len(record["features"]["tables"])),
        flag(entry["origin"] == "rule"),
    ]
    assert len(values) == len(NAMES)
    return values
