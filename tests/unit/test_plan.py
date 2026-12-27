import json
from typing import Any

import pytest

from querydatabase.analyzer.plan import parse_plan


def node(node_type: str, total_ms: float, loops: float = 1, **extra: Any) -> dict[str, Any]:
    return {
        "Node Type": node_type,
        "Plan Rows": 10,
        "Total Cost": 100.0,
        "Actual Rows": 5.0,
        "Actual Loops": loops,
        "Actual Total Time": total_ms,
        "Shared Hit Blocks": 3,
        **extra,
    }


def explain(plan: dict[str, Any], execution_ms: float = 50.0) -> list[dict[str, Any]]:
    return [{"Plan": plan, "Planning Time": 0.2, "Execution Time": execution_ms}]


def test_node_ids_are_tree_paths() -> None:
    inner = node("Seq Scan", 5.0, Plans=[node("Result", 1.0)])
    plan = parse_plan(explain(node("Hash Join", 30.0, Plans=[node("Seq Scan", 10.0), inner])))
    assert [n.node_id for n in plan.root.walk()] == ["0", "0.0", "0.1", "0.1.0"]


def test_exclusive_time_subtracts_children_and_multiplies_loops() -> None:
    # Inner index scan runs 100 times at 0.1 ms each = 10 ms total.
    loop = node(
        "Nested Loop",
        25.0,
        Plans=[node("Seq Scan", 5.0), node("Index Scan", 0.1, loops=100)],
    )
    plan = parse_plan(explain(loop))
    root, outer, inner = plan.root.walk()
    assert inner.inclusive_ms == pytest.approx(10.0)
    assert root.exclusive_ms == pytest.approx(10.0)
    assert outer.exclusive_ms == pytest.approx(5.0)


def test_exclusive_time_is_clamped_at_zero() -> None:
    plan = parse_plan(explain(node("Limit", 1.0, Plans=[node("Sort", 3.0)])))
    assert plan.root.exclusive_ms == 0.0


def test_never_executed_node_has_zero_time() -> None:
    plan = parse_plan(explain(node("Hash Join", 2.0, Plans=[node("Seq Scan", 0.0, loops=0)])))
    assert plan.root.children[0].inclusive_ms == 0.0


def test_maps_fields_and_keeps_details_without_buffer_noise() -> None:
    extra: dict[str, Any] = {
        "Relation Name": "orders",
        "Filter": "(status = 1)",
        "Rows Removed by Filter": 900,
    }
    raw = node("Seq Scan", 4.0, **extra)
    scan = parse_plan(json.dumps(explain(raw))).root
    assert scan.relation == "orders"
    assert scan.rows_removed_by_filter == 900
    assert scan.details == {"Filter": "(status = 1)"}


def test_plain_explain_is_not_analyzed() -> None:
    raw = {"Node Type": "Seq Scan", "Plan Rows": 10, "Total Cost": 1.0}
    plan = parse_plan([{"Plan": raw}])
    assert not plan.analyzed
    assert plan.root.exclusive_ms is None
    assert plan.execution_ms is None


@pytest.mark.parametrize("bad", ["[]", "{}", '[{"Plan": {}}, {"Plan": {}}]'])
def test_rejects_non_plans(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_plan(bad)
