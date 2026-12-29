import json
import random
from pathlib import Path
from typing import Any

from querydatabase.candidates.validator import Estimate
from querydatabase.contracts import IndexCandidate, Measurement, QueryFeatures, TableFeatures
from querydatabase.datagen.label import (
    RANDOM_MEASURED,
    TOP_BY_HYPOPG,
    append_record,
    best_label,
    query_seed,
    random_variations,
    read_records,
    select_for_measurement,
)


def test_query_seed_keeps_numeric_ids_and_hashes_job_ids() -> None:
    assert query_seed(2026, "syn_clinic-0042") == 2068  # unchanged for existing labels
    assert query_seed(2026, "job-1a") == query_seed(2026, "job-1a") != query_seed(2026, "job-1b")


def test_half_written_last_line_is_dropped_and_truncated(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    append_record(path, {"query_id": "a"})
    append_record(path, {"query_id": "b"})
    with path.open("a") as f:
        f.write('{"query_id": "c", "stat')  # killed mid-write
    assert [r["query_id"] for r in read_records(path)] == ["a", "b"]
    assert path.read_text().endswith("}\n")
    append_record(path, {"query_id": "c"})
    assert [r["query_id"] for r in read_records(path)] == ["a", "b", "c"]


def test_missing_file_has_no_records(tmp_path: Path) -> None:
    assert read_records(tmp_path / "none.jsonl") == []


FEATURES = QueryFeatures(
    tables=(
        TableFeatures(schema_name="s", table="t", equality=("a",), referenced=("a", "b", "c", "d")),
    )
)


def test_random_variations_are_valid_and_seeded() -> None:
    first = random_variations(FEATURES, random.Random(1))
    assert first == random_variations(FEATURES, random.Random(1))
    assert len(first) == 10
    for c in first:
        assert set(c.columns) | set(c.include) <= {"a", "b", "c", "d"}


def estimate(ratio: float, used: bool = True, column: str = "a") -> Estimate:
    candidate = IndexCandidate(schema_name="s", table="t", columns=(column,), source="rule")
    return Estimate(candidate, base_cost=100.0, cost=100.0 * ratio, used=used)


def test_selection_takes_best_estimates_plus_random_others() -> None:
    estimates = [estimate(0.1 + i / 100, column=f"c{i}") for i in range(12)]
    estimates += [estimate(1.0, used=False, column=f"u{i}") for i in range(5)]
    chosen = select_for_measurement(estimates, random.Random(3))
    reasons = [reason for _, reason in chosen]
    assert reasons.count("hypopg_top") == TOP_BY_HYPOPG
    assert reasons.count("random") == RANDOM_MEASURED
    top = [e.cost_ratio for e, r in chosen if r == "hypopg_top"]
    assert top == sorted(top) and top[0] == 0.1


def test_selection_with_nothing_promising_is_random_only() -> None:
    chosen = select_for_measurement([estimate(1.0, used=False)], random.Random(0))
    assert [reason for _, reason in chosen] == ["random"]


def measurement(speedup: float, base: float = 100.0, bytes_: int = 1000, **kw: Any) -> Measurement:
    candidate = kw.pop("candidate", IndexCandidate(table="t", columns=("a",), source="rule"))
    return Measurement(
        query_id="q",
        candidate=candidate,
        status="ok",
        baseline_ms=(base,) * 7,
        candidate_ms=(base / speedup,) * 7,
        speedup=speedup,
        ci_low=speedup * 0.9,
        ci_high=speedup * 1.1,
        index_used=True,
        index_bytes=bytes_,
        build_ms=1.0,
        attempts=1,
        environment_id="e",
    )


def test_label_is_best_helpful_measurement() -> None:
    other = IndexCandidate(table="t", columns=("b",), source="rule")
    result = best_label([measurement(2.0), measurement(3.0, candidate=other), measurement(1.05)])
    assert result["speedup"] == 3.0 and result["helpful_count"] == 2
    assert json.dumps(result["index"])  # serialisable
    assert result["index"]["columns"] == ["b"]


def test_no_helpful_measurement_means_empty_label() -> None:
    result = best_label([measurement(1.05), measurement(3.0, base=4.0)])  # 4 ms saves too little
    assert result == {"index": None, "speedup": None, "helpful_count": 0}
