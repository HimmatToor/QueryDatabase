"""Rule-based findings on analyzed plans. Rules are documented in docs/decisions.md."""

from collections.abc import Iterator

from querypilot.contracts import AnalyzedPlan, PlanFinding, PlanNode

SEQ_SCAN_MIN_ROWS_READ = 10_000  # per loop
SEQ_SCAN_MAX_KEPT_SHARE = 0.05
FILTER_MIN_REMOVED_RATIO = 10.0
FILTER_MIN_REMOVED_TOTAL = 1_000
MISESTIMATE_MIN_RATIO = 10.0
MISESTIMATE_MIN_ROWS = 100
NESTED_LOOP_MIN_INNER_LOOPS = 1_000

INDEX_SCANS = {"Index Scan", "Index Only Scan", "Bitmap Index Scan"}
FILTERED_INDEX_SCANS = {"Index Scan", "Index Only Scan", "Bitmap Heap Scan"}
SORTS = {"Sort", "Incremental Sort"}


def detect(plan: AnalyzedPlan) -> list[PlanFinding]:
    """All findings, most severe first. Plans without ANALYZE yield none."""
    if not plan.analyzed or not plan.execution_ms:
        return []
    total = plan.execution_ms
    findings = [
        *_seq_scans(plan.root, total),
        *_filter_after_scans(plan.root, total),
        *_misestimates(plan.root, total),
        *_disk_sorts(plan.root, total),
        *_nested_loop_blowups(plan.root, total),
    ]
    return sorted(findings, key=lambda f: (-f.severity, f.node_id, f.kind))


def _share(ms: float | None, total: float) -> float:
    return min(max((ms or 0.0) / total, 0.0), 1.0)


def _executed(node: PlanNode) -> bool:
    return bool(node.actual_loops) and node.actual_rows is not None


def _seq_scans(root: PlanNode, total: float) -> Iterator[PlanFinding]:
    for node in root.walk():
        if node.node_type != "Seq Scan" or not _executed(node) or "Filter" not in node.details:
            continue
        kept = node.actual_rows or 0.0
        read = kept + (node.rows_removed_by_filter or 0.0)
        if read >= SEQ_SCAN_MIN_ROWS_READ and kept / read < SEQ_SCAN_MAX_KEPT_SHARE:
            yield PlanFinding(
                kind="seq_scan",
                node_id=node.node_id,
                severity=_share(node.exclusive_ms, total),
                evidence={
                    "relation": node.relation,
                    "filter": node.details["Filter"],
                    "rows_read_per_loop": read,
                    "kept_share": kept / read,
                    "loops": node.actual_loops,
                },
            )


def _filter_after_scans(root: PlanNode, total: float) -> Iterator[PlanFinding]:
    for node in root.walk():
        if node.node_type not in FILTERED_INDEX_SCANS or not _executed(node):
            continue
        removed = (node.rows_removed_by_filter or 0.0) + (node.rows_removed_by_recheck or 0.0)
        kept = node.actual_rows or 0.0
        removed_total = removed * (node.actual_loops or 0.0)
        if (
            removed >= FILTER_MIN_REMOVED_RATIO * max(kept, 1.0)
            and removed_total >= FILTER_MIN_REMOVED_TOTAL
        ):
            yield PlanFinding(
                kind="filter_after_scan",
                node_id=node.node_id,
                severity=_share(node.exclusive_ms, total),
                evidence={
                    "relation": node.relation,
                    "index": node.index_name or _bitmap_index(node),
                    "filter": node.details.get("Filter"),
                    "removed_per_loop": removed,
                    "kept_per_loop": kept,
                },
            )


def _bitmap_index(node: PlanNode) -> str | None:
    return next((n.index_name for n in node.walk() if n.index_name), None)


def _stops_early(parent: PlanNode, child: PlanNode) -> bool:
    """Whether the parent may stop pulling rows from this child before it is exhausted."""
    if parent.node_type == "Limit":
        return True
    return child.parent_relationship == "Inner" and parent.details.get("Join Type") in {
        "Semi",
        "Anti",
    }


def _misestimates(root: PlanNode, total: float) -> Iterator[PlanFinding]:
    """Flag the deepest misestimated nodes; their parents inherit the error.

    Below a Limit or the inner side of a semi/anti join, a node may legitimately
    return fewer rows than estimated, so only underestimates count there.
    """

    def visit(node: PlanNode, may_stop_early: bool) -> tuple[list[PlanFinding], bool]:
        found: list[PlanFinding] = []
        child_flagged = False
        for child in node.children:
            child_found, flagged = visit(child, may_stop_early or _stops_early(node, child))
            found += child_found
            child_flagged = child_flagged or flagged
        if child_flagged or not _executed(node):
            return found, child_flagged
        estimated, actual = node.plan_rows, node.actual_rows or 0.0
        ratio = max(estimated, actual) / max(min(estimated, actual), 1.0)
        if may_stop_early and actual < estimated:
            return found, False
        if ratio >= MISESTIMATE_MIN_RATIO and max(estimated, actual) >= MISESTIMATE_MIN_ROWS:
            found.append(
                PlanFinding(
                    kind="row_misestimate",
                    node_id=node.node_id,
                    severity=_share(node.inclusive_ms, total),
                    evidence={
                        "node_type": node.node_type,
                        "relation": node.relation,
                        "estimated_rows": estimated,
                        "actual_rows": actual,
                        "direction": "under" if actual > estimated else "over",
                    },
                )
            )
            return found, True
        return found, False

    yield from visit(root, may_stop_early=False)[0]


def _disk_sorts(root: PlanNode, total: float) -> Iterator[PlanFinding]:
    for node in root.walk():
        if node.node_type in SORTS and node.details.get("Sort Space Type") == "Disk":
            yield PlanFinding(
                kind="disk_sort",
                node_id=node.node_id,
                severity=_share(node.exclusive_ms, total),
                evidence={
                    "sort_key": node.details.get("Sort Key"),
                    "sort_method": node.details.get("Sort Method"),
                    "space_kb": node.details.get("Sort Space Used"),
                },
            )


def _nested_loop_blowups(root: PlanNode, total: float) -> Iterator[PlanFinding]:
    for node in root.walk():
        if node.node_type != "Nested Loop":
            continue
        inner = next((c for c in node.children if c.parent_relationship == "Inner"), None)
        if inner is None or (inner.actual_loops or 0.0) < NESTED_LOOP_MIN_INNER_LOOPS:
            continue
        if any(n.node_type in INDEX_SCANS for n in inner.walk()):
            continue
        yield PlanFinding(
            kind="nested_loop_blowup",
            node_id=node.node_id,
            severity=_share(node.inclusive_ms, total),
            evidence={
                "inner_node": inner.node_type,
                "inner_relation": inner.relation,
                "inner_loops": inner.actual_loops,
            },
        )
