import json
from pathlib import Path
from typing import Any

import pytest

from querydatabase.datagen.label import append_record
from querydatabase.eval import data, dexter, extra


def test_dexter_output_is_parsed_into_validated_candidates() -> None:
    output = (
        "Index found: syn_hotel.booking (guest_id, created_on)\n"
        "Index found: syn_hotel.stay (phase)\n"
    )
    found = dexter.parse(output)
    assert [(c.table, c.columns) for c in found] == [
        ("booking", ("guest_id", "created_on")),
        ("stay", ("phase",)),
    ]
    assert dexter.parse("No new indexes found\n") == []


def test_dexter_command_keeps_the_password_out_of_the_arguments() -> None:
    args, env = dexter.command(
        "host=h port=1 dbname=sandbox user=qp_runner password=pw", "s", "SELECT 1"
    )
    assert "pw" not in " ".join(args) and env["PGPASSWORD"] == "pw"
    assert "--create" not in args and args[-2:] == ["-s", "SELECT 1"]
    assert "PGOPTIONS=-c search_path=s,public" in args


def index(column: str) -> dict[str, object]:
    return {"schema_name": "s", "table": "t", "columns": [column], "include": [], "source": "rule"}


def test_missing_skips_picks_measured_in_labelling_or_earlier_extra_runs(tmp_path: Path) -> None:
    records = [{"query_id": "q1", "measurements": [{"candidate": index("a")}]}]
    picks = {"q1": {"schema": "s", "picks": [index("a"), index("b"), index("c")]}}
    path = tmp_path / "extra.jsonl"
    append_record(path, {"query_id": "q1", "candidate": index("b")})
    todo = extra.missing(records, picks, path)
    assert [c.columns for c in todo["q1"]] == [("c",)]


def test_test_split_is_sealed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(data, "TEST_SPLIT_OPEN", False)
    manifest = tmp_path / "splits.json"
    manifest.write_text(json.dumps({"splits": {"x": "test", "y": "validation"}}))
    assert data.schemas("validation", manifest) == ["y"]
    with pytest.raises(ValueError):
        data.load("test", tmp_path, manifest)


def test_row_estimates_are_swapped_without_touching_the_rest() -> None:
    relations: list[list[object]] = [["t", 101, 9], ["t_pkey", 99, 3]]
    details: dict[str, Any] = {"host": {"cpus": 8}, "dataset": {"relations": relations}}
    rebuilt = extra.with_row_estimates(details, {"t": 100.0, "t_pkey": 100.0})
    assert rebuilt["dataset"]["relations"] == [["t", 100, 9], ["t_pkey", 100, 3]]
    assert relations[0][1] == 101  # input untouched


def test_generator_predictions_become_a_method_with_serving_stats(tmp_path: Path) -> None:
    from querydatabase.eval import report

    line = {
        "query_id": "q1",
        "schema": "s",
        "candidates": [index("a") | {"source": "llm"}],
        "valid": True,
        "seconds": 2.0,
        "peak_rss_mb": 900.0,
        "finish_reason": "stop",
    }
    append_record(report.generator_path("validation", "base_q4", tmp_path), line)
    methods, stats = report.generator_methods("validation", tmp_path)
    picks = methods["generator_base_q4"]({"query_id": "q1", "probe_ms": 50.0})
    assert [c.columns for c in picks] == [("a",)]
    assert methods["generator_base_q4"]({"query_id": "q1", "probe_ms": 1.0}) == []
    assert stats["base_q4"]["valid_output_rate"] == 1.0
    assert stats["base_q4"]["latency_s"]["p95"] == 2.0


def test_comparisons_cover_only_methods_that_ran() -> None:
    from querydatabase.contracts import IndexCandidate
    from querydatabase.eval import metrics, report

    hit = metrics.Outcome("ok", 3.0, True)
    scores = {
        name: [metrics.score("q1", "s", picks, {metrics.key(index("a")): hit})]
        for name, picks in [
            ("ranker", [IndexCandidate.model_validate(index("a"))]),
            ("pipeline_finetuned_q4", []),
        ]
    }
    found = report.comparisons(scores, seed=1)
    assert list(found) == ["pipeline_finetuned_q4_minus_ranker"]
    assert found["pipeline_finetuned_q4_minus_ranker"]["hit_at_1"]["value"] == -1.0


def test_gated_puts_generator_picks_first_and_follows_the_ranker_on_silence() -> None:
    from querydatabase.contracts import IndexCandidate
    from querydatabase.eval import report

    a, b = (IndexCandidate.model_validate(index(c)) for c in "ab")
    a_llm = a.model_copy(update={"source": "llm"})

    def ranker(record: dict[str, Any]) -> list[IndexCandidate]:
        return [] if record["quiet"] else [a, b]

    def generator(record: dict[str, Any]) -> list[IndexCandidate]:
        return list(record["proposed"])

    loose = report.gated(generator, ranker, strict=False)
    strict = report.gated(generator, ranker, strict=True)
    assert [c.columns for c in loose({"quiet": False, "proposed": [a_llm]})] == [("a",), ("b",)]
    assert loose({"quiet": False, "proposed": [a_llm]})[0].source == "llm"
    assert loose({"quiet": True, "proposed": [a_llm]}) == []
    assert [c.columns for c in loose({"quiet": False, "proposed": []})] == [("a",), ("b",)]
    assert strict({"quiet": False, "proposed": []}) == []


def test_comparisons_by_dataset_pool_synthetic_schemas() -> None:
    from querydatabase.contracts import IndexCandidate
    from querydatabase.eval import metrics, report

    hit = metrics.Outcome("ok", 3.0, True)
    a = IndexCandidate.model_validate(index("a"))
    rows = [("q1", "syn_x", [a]), ("q2", "syn_y", [a]), ("q3", "job", [])]
    scores = {
        "ranker": [metrics.score(q, s, p, {metrics.key(index("a")): hit}) for q, s, p in rows],
        "pipeline_finetuned_q4": [
            metrics.score(q, s, [], {metrics.key(index("a")): hit}) for q, s, _ in rows
        ],
    }
    found = report.comparisons_by_dataset(scores, seed=1)
    assert list(found) == ["job", "synthetic"]
    synthetic = found["synthetic"]["pipeline_finetuned_q4_minus_ranker"]
    assert synthetic["hit_at_1"]["value"] == -1.0
    assert found["job"]["pipeline_finetuned_q4_minus_ranker"]["hit_at_1"]["value"] == 0.0
