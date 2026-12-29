from typing import Any

import pytest

from querydatabase.datagen.report import counts, samples, summarize

INDEX_A = {"schema_name": "s", "table": "t", "columns": ["a"], "include": [], "source": "rule"}
INDEX_B = {"schema_name": "s", "table": "t", "columns": ["b"], "include": [], "source": "rule"}


def record(i: int, label: dict[str, Any] | None, fast: bool = False, **kw: Any) -> dict[str, Any]:
    return {
        "query_id": f"s-{i:04d}",
        "schema": "s",
        "split": kw.get("split", "train"),
        "shape": kw.get("shape", "point"),
        "sql": "SELECT 1",
        "status": "labelled",
        "fast": fast,
        "probe_ms": 2.0 if fast else 50.0,
        "seconds": 10.0,
        "candidates": [
            {
                "candidate": INDEX_A,
                "origin": "rule",
                "estimated_cost_ratio": 0.2,
                "used_in_hypothetical_plan": True,
            },
            {
                "candidate": INDEX_B,
                "origin": "random",
                "estimated_cost_ratio": 0.5,
                "used_in_hypothetical_plan": True,
            },
        ],
        "measurements": [
            {"status": "ok", "candidate": INDEX_A, "speedup": 2.0, "index_used": True}
        ],
        "label": {
            "index": label,
            "speedup": 3.0 if label else None,
            "helpful_count": 1 if label else 0,
        },
    }


def test_summary_counts_and_hypopg_agreement() -> None:
    records = [
        record(0, INDEX_A),
        record(1, INDEX_B, shape="join"),
        record(2, None),
        record(3, None, fast=True),
        {
            "query_id": "s-0004",
            "schema": "s",
            "split": "train",
            "status": "skipped_slow",
            "seconds": 10.0,
        },
    ]
    s = summarize(records, planned_queries=100)
    assert s["labelled"] == 4 and s["status"]["skipped_slow"] == 1
    assert s["index_helps_share"] == 0.5
    assert s["no_index_helps_share_at_least_5ms"] == pytest.approx(1 / 3)
    assert s["hypopg_top_is_measured_best"] == 0.5
    assert s["measured_best_hypopg_rank"] == {"1": 1, "2": 1}
    assert s["best_index_origin"] == {"rule": 1, "random": 1}
    assert s["projected_hours_for_planned"] == pytest.approx(10.0 * 100 / 3600)
    assert len(samples(records)) == 4


def test_counts_cover_the_test_split_without_outcomes() -> None:
    records = [record(0, INDEX_A, split="test"), record(1, None), record(2, None)]
    assert counts(records) == {"test/s": {"labelled": 1}, "train/s": {"labelled": 2}}


def test_test_split_is_refused() -> None:
    with pytest.raises(ValueError):
        summarize([record(0, None, split="test")])
