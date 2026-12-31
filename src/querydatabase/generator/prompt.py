"""The generator prompt. The same text serves the untuned baseline, fine-tuning and serving.

Input: the query, statistics of only the tables it reads (the <schema>.tables.json format
from `label.table_stats`) and a compact summary of its EXPLAIN ANALYZE plan.
"""

from collections.abc import Mapping
from typing import Any

from querydatabase.contracts import AnalyzedPlan, PlanNode, QueryFeatures

SYSTEM = """You are a PostgreSQL index advisor. You get one SELECT query, statistics for the \
tables it reads, and its EXPLAIN ANALYZE plan. Propose B-tree indexes that would make this \
query faster.

Rules:
- Use only the tables and columns listed.
- At most 3 indexes, best first. Each has 1 to 4 key columns and optional INCLUDE columns.
- Do not repeat an index that already exists or is a prefix of an existing one.
- If no index would make the query at least 1.2x faster and save at least 5 ms, return an \
empty list.

Reply with JSON only: {"indexes": [{"table": "...", "columns": ["..."], "include": []}]}"""

PLAN_DETAILS = ("Index Cond", "Filter", "Hash Cond", "Join Filter", "Sort Key", "Group Key")
MAX_DETAIL_CHARS = 120
MAX_PLAN_NODES = 30


def _number(value: float | None, digits: int = 2) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def _table_lines(name: str, stats: Mapping[str, Any]) -> list[str]:
    indexes = ", ".join(f"({', '.join(i)})" for i in stats["indexes"]) or "none"
    lines = [f"{name}: {int(stats['rows']):,} rows; existing indexes: {indexes}"]
    for column, c in stats["columns"].items():
        distinct = "-" if c.get("distinct") is None else f"{int(c['distinct']):,}"
        null = "-" if c.get("null_frac") is None else f"{100 * c['null_frac']:.0f}%"
        lines.append(
            f"  {column} {c['type']} distinct={distinct} null={null} "
            f"corr={_number(c.get('correlation'))}"
        )
    return lines


def _detail(value: Any) -> str:
    text = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
    return text if len(text) <= MAX_DETAIL_CHARS else text[: MAX_DETAIL_CHARS - 3] + "..."


def _node_line(node: PlanNode, depth: int, total_ms: float | None) -> str:
    name = node.node_type + (f" on {node.relation}" if node.relation else "")
    if node.index_name:
        name += f" using {node.index_name}"
    parts = []
    if total_ms and node.exclusive_ms is not None:
        parts.append(f"{100 * node.exclusive_ms / total_ms:.0f}% of time")
    rows = f"rows={node.actual_rows:,.0f}" if node.actual_rows is not None else ""
    parts.append(f"{rows} (est {node.plan_rows:,.0f})".strip())
    if node.actual_loops and node.actual_loops > 1:
        parts.append(f"loops={node.actual_loops:,.0f}")
    for key in PLAN_DETAILS:
        if key in node.details:
            parts.append(f"{key.lower()}: {_detail(node.details[key])}")
    if node.rows_removed_by_filter:
        parts.append(f"removed by filter={node.rows_removed_by_filter:,.0f}")
    return f"{'  ' * depth}- {name}: " + "; ".join(parts)


def _plan_lines(plan: AnalyzedPlan) -> list[str]:
    total = sum(n.exclusive_ms or 0.0 for n in plan.root.walk()) or None
    header = (
        f"Plan (EXPLAIN ANALYZE, {plan.execution_ms:.1f} ms):"
        if plan.analyzed and plan.execution_ms is not None
        else "Plan (EXPLAIN only, no timings):"
    )
    lines = [header]
    for node in plan.root.walk():
        if len(lines) > MAX_PLAN_NODES:
            lines.append("- ...")
            break
        lines.append(_node_line(node, node.node_id.count("."), total))
    return lines


def user_message(
    sql: str, features: QueryFeatures, tables: Mapping[str, Any], plan: AnalyzedPlan
) -> str:
    """The user turn: query, the statistics of each table it reads, plan summary."""
    lines = ["Query:", sql.strip(), "", "Tables:"]
    seen = set()
    for t in features.tables:
        if t.table in tables and t.table not in seen:
            seen.add(t.table)
            lines += _table_lines(t.table, tables[t.table])
    lines += ["", *_plan_lines(plan)]
    return "\n".join(lines)


def messages(
    sql: str, features: QueryFeatures, tables: Mapping[str, Any], plan: AnalyzedPlan
) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": user_message(sql, features, tables, plan)},
    ]
