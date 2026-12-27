"""Parse EXPLAIN (FORMAT JSON) output into PlanNode trees."""

import json
from typing import Any

from querydatabase.contracts import AnalyzedPlan, PlanNode

# Raw keys mapped to PlanNode fields; everything else (minus buffers) goes to details.
_MAPPED = {
    "Node Type",
    "Relation Name",
    "Index Name",
    "Parent Relationship",
    "Plan Rows",
    "Total Cost",
    "Actual Rows",
    "Actual Loops",
    "Actual Total Time",
    "Rows Removed by Filter",
    "Rows Removed by Index Recheck",
    "Plans",
}
_NOISE = ("Blocks", "Startup Cost", "Plan Width", "Parallel Aware", "Async Capable", "Disabled")


def parse_plan(explain_output: str | list[Any] | dict[str, Any]) -> AnalyzedPlan:
    """Accept the JSON text, the decoded list, or its single top-level object."""
    data: Any = json.loads(explain_output) if isinstance(explain_output, str) else explain_output
    if isinstance(data, list):
        if len(data) != 1:
            raise ValueError("expected EXPLAIN output for exactly one statement")
        data = data[0]
    if not isinstance(data, dict) or "Plan" not in data:
        raise ValueError("not EXPLAIN (FORMAT JSON) output: missing 'Plan'")

    root = _parse_node(data["Plan"], "0")
    return AnalyzedPlan(
        root=root,
        analyzed=root.actual_loops is not None,
        execution_ms=data.get("Execution Time"),
        planning_ms=data.get("Planning Time"),
    )


def _parse_node(raw: dict[str, Any], node_id: str) -> PlanNode:
    children = tuple(
        _parse_node(child, f"{node_id}.{i}") for i, child in enumerate(raw.get("Plans", []))
    )
    loops = raw.get("Actual Loops")
    inclusive = None if loops is None else raw.get("Actual Total Time", 0.0) * loops
    exclusive = None
    if inclusive is not None:
        below = sum(child.inclusive_ms or 0.0 for child in children)
        exclusive = max(inclusive - below, 0.0)

    return PlanNode(
        node_id=node_id,
        node_type=raw["Node Type"],
        relation=raw.get("Relation Name"),
        index_name=raw.get("Index Name"),
        parent_relationship=raw.get("Parent Relationship"),
        plan_rows=raw["Plan Rows"],
        total_cost=raw["Total Cost"],
        actual_rows=raw.get("Actual Rows"),
        actual_loops=loops,
        inclusive_ms=inclusive,
        exclusive_ms=exclusive,
        rows_removed_by_filter=raw.get("Rows Removed by Filter"),
        rows_removed_by_recheck=raw.get("Rows Removed by Index Recheck"),
        details={
            key: value
            for key, value in raw.items()
            if key not in _MAPPED and not key.endswith(_NOISE)
        },
        children=children,
    )
