"""Rule edge cases on synthetic plans. Realistic plans are covered by the fixture tests."""

from typing import Any

from querydatabase.analyzer.detectors import detect
from querydatabase.analyzer.plan import parse_plan
from querydatabase.contracts import PlanFinding


def node(node_type: str, **extra: Any) -> dict[str, Any]:
    """A raw plan node; `rows` and `plan_rows` default to 10, other keys are raw EXPLAIN keys."""
    raw = {
        "Node Type": node_type,
        "Plan Rows": extra.pop("plan_rows", 10),
        "Total Cost": 1.0,
        "Actual Rows": extra.pop("rows", 10),
        "Actual Loops": 1,
        "Actual Total Time": 10.0,
    }
    return raw | extra


def findings(plan: dict[str, Any]) -> list[PlanFinding]:
    return detect(parse_plan([{"Plan": plan, "Execution Time": 20.0}]))


def kinds(plan: dict[str, Any]) -> list[str]:
    return [f.kind for f in findings(plan)]


def seq_scan(kept: float, removed: float, **extra: Any) -> dict[str, Any]:
    fields = {"Filter": "(x = 1)", "Rows Removed by Filter": removed, "Relation Name": "t"}
    return node("Seq Scan", rows=kept, plan_rows=kept, **fields, **extra)


def test_selective_seq_scan_on_large_table() -> None:
    [finding] = findings(seq_scan(kept=100, removed=99_900))
    assert finding.kind == "seq_scan"
    assert finding.severity == 0.5
    assert finding.evidence["relation"] == "t"


def test_seq_scan_thresholds() -> None:
    assert kinds(seq_scan(kept=100, removed=9_000)) == []  # under 10k rows read
    assert kinds(seq_scan(kept=6_000, removed=94_000)) == []  # keeps 6%
    unfiltered = node("Seq Scan", rows=100_000, plan_rows=100_000)
    assert kinds(unfiltered) == []


def test_filter_after_index_scan() -> None:
    scan = node(
        "Index Scan", rows=50, plan_rows=50, **{"Index Name": "i", "Rows Removed by Filter": 5_000}
    )
    [finding] = findings(scan)
    assert finding.kind == "filter_after_scan"
    assert finding.evidence["index"] == "i"
    assert kinds(node("Index Scan", rows=50, **{"Rows Removed by Filter": 400})) == []


def test_bitmap_recheck_counts_and_names_child_index() -> None:
    bitmap = node(
        "Bitmap Heap Scan",
        rows=10,
        plan_rows=10,
        **{
            "Rows Removed by Index Recheck": 2_000,
            "Plans": [node("Bitmap Index Scan", **{"Index Name": "bix"})],
        },
    )
    [finding] = findings(bitmap)
    assert finding.evidence["index"] == "bix"


def test_misestimate_flags_deepest_node_only() -> None:
    scan = node("Seq Scan", rows=5_000, plan_rows=50)
    agg = node("Aggregate", rows=5_000, plan_rows=50, Plans=[scan])
    [finding] = findings(agg)
    assert finding.kind == "row_misestimate"
    assert finding.node_id == "0.0"
    assert finding.evidence["direction"] == "under"


def test_misestimate_needs_ratio_and_size() -> None:
    assert kinds(node("Seq Scan", rows=90, plan_rows=1)) == []  # under 100 rows
    assert kinds(node("Seq Scan", rows=500, plan_rows=100)) == []  # 5x
    assert kinds(node("Seq Scan", rows=0, plan_rows=2_000)) == ["row_misestimate"]


def test_overestimate_below_limit_is_expected() -> None:
    scan = node("Seq Scan", rows=10, plan_rows=200_000)
    assert kinds(node("Limit", Plans=[scan])) == []
    underestimate = node("Seq Scan", rows=5_000, plan_rows=10)
    assert kinds(node("Limit", Plans=[underestimate])) == ["row_misestimate"]


def test_sort_shields_children_from_limit() -> None:
    # The sort reads its whole input, so the scan's overestimate is real (TPC-H Q18).
    scan = node("Seq Scan", rows=35, plan_rows=160_000)
    limit = node("Limit", Plans=[node("Sort", rows=5, plan_rows=100, Plans=[scan])])
    [finding] = findings(limit)
    assert finding.node_id == "0.0.0"


def test_final_aggregate_misestimate_is_ignored() -> None:
    # Group count is off but no plan choice depends on it (TPC-H Q7).
    scan = node("Seq Scan", rows=600, plan_rows=600)
    assert kinds(node("Aggregate", rows=4, plan_rows=611, Plans=[scan])) == []


def test_aggregate_below_join_counts() -> None:
    agg = node(
        "Aggregate", rows=5_000, plan_rows=10, **{"Parent Relationship": "Inner", "Plans": []}
    )
    outer = node("Seq Scan", **{"Parent Relationship": "Outer"})
    [finding] = findings(node("Hash Join", Plans=[outer, agg]))
    assert finding.node_id == "0.1"


def test_overestimate_on_semi_join_inner_is_expected() -> None:
    outer = node("Seq Scan", **{"Parent Relationship": "Outer"})
    inner = node("Seq Scan", rows=1, plan_rows=5_000, **{"Parent Relationship": "Inner"})
    semi = node("Nested Loop", **{"Join Type": "Semi", "Plans": [outer, inner]})
    assert kinds(semi) == []
    inner_join = node("Nested Loop", **{"Join Type": "Inner", "Plans": [outer, inner]})
    assert kinds(inner_join) == ["row_misestimate"]


def test_disk_sort() -> None:
    sort = node("Sort", **{"Sort Space Type": "Disk", "Sort Method": "external merge"})
    assert kinds(sort) == ["disk_sort"]
    assert kinds(node("Sort", **{"Sort Space Type": "Memory"})) == []


def nested_loop(inner: dict[str, Any]) -> dict[str, Any]:
    outer = node("Seq Scan", **{"Parent Relationship": "Outer"})
    return node("Nested Loop", Plans=[outer, inner | {"Parent Relationship": "Inner"}])


def test_nested_loop_blowup_without_index() -> None:
    assert kinds(nested_loop(node("Seq Scan", **{"Actual Loops": 2_000}))) == ["nested_loop_blowup"]


def test_nested_loop_with_index_or_few_loops_is_fine() -> None:
    assert kinds(nested_loop(node("Index Scan", **{"Actual Loops": 2_000}))) == []
    assert kinds(nested_loop(node("Seq Scan", **{"Actual Loops": 10}))) == []


def test_never_executed_nodes_are_ignored() -> None:
    assert kinds(seq_scan(kept=0, removed=0, **{"Actual Loops": 0})) == []


def test_plain_explain_has_no_findings() -> None:
    raw = {"Node Type": "Seq Scan", "Plan Rows": 10, "Total Cost": 1.0, "Filter": "(x = 1)"}
    assert detect(parse_plan([{"Plan": raw}])) == []


def test_sorted_by_severity() -> None:
    small = seq_scan(kept=10, removed=50_000, **{"Actual Total Time": 2.0})
    large = seq_scan(kept=10, removed=50_000, **{"Actual Total Time": 8.0})
    plan = node("Append", rows=20, plan_rows=20, Plans=[small, large])
    assert [f.node_id for f in findings(plan)] == ["0.1", "0.0"]
