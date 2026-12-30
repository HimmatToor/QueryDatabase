import json
from typing import Any

from querydatabase.analyzer.plan import parse_plan
from querydatabase.contracts import QueryFeatures, TableFeatures
from querydatabase.generator import output, prompt

TABLES: dict[str, Any] = {
    "t": {
        "rows": 2_000_000.0,
        "columns": {
            "a": {"type": "integer", "distinct": 50.0, "null_frac": 0.0, "correlation": 0.5},
            "b": {"type": "date", "distinct": None, "null_frac": None, "correlation": None},
        },
        "indexes": [["a"]],
    },
    "unused": {"rows": 1.0, "columns": {}, "indexes": []},
}
FEATURES = QueryFeatures(
    tables=(TableFeatures(schema_name="s", table="t", equality=("a",), referenced=("a", "b")),)
)
PLAN = parse_plan(
    [
        {
            "Plan": {
                "Node Type": "Seq Scan",
                "Relation Name": "t",
                "Plan Rows": 10,
                "Total Cost": 1.0,
                "Actual Total Time": 20.0,
                "Actual Loops": 1,
                "Actual Rows": 12,
                "Filter": "(a = 3)",
                "Rows Removed by Filter": 1999988,
            },
            "Execution Time": 20.5,
        }
    ]
)


def test_prompt_lists_only_the_query_tables_with_stats_and_plan() -> None:
    text = prompt.user_message("SELECT b FROM t WHERE a = 3", FEATURES, TABLES, PLAN)
    assert "t: 2,000,000 rows; existing indexes: (a)" in text
    assert "a integer distinct=50 null=0% corr=0.50" in text
    assert "b date distinct=- null=- corr=-" in text
    assert "unused" not in text
    assert "- Seq Scan on t: 100% of time; rows=12 (est 10); filter: (a = 3)" in text
    assert "removed by filter=1,999,988" in text and "20.5 ms" in text
    roles = [m["role"] for m in prompt.messages("SELECT 1", FEATURES, TABLES, PLAN)]
    assert roles == ["system", "user"]


def test_target_is_one_index_or_an_empty_list() -> None:
    index = {
        "schema_name": "s",
        "table": "t",
        "columns": ["a", "b"],
        "include": [],
        "source": "rule",
    }
    assert json.loads(output.target(index)) == {
        "indexes": [{"table": "t", "columns": ["a", "b"], "include": []}]
    }
    assert output.target(None) == '{"indexes": []}'


def test_parse_keeps_valid_candidates_and_flags_problems() -> None:
    good = output.parse(
        output.target({"table": "t", "columns": ["b"], "include": ["a"]}), "s", TABLES
    )
    assert good.valid and good.candidates[0].source == "llm"
    assert good.candidates[0].schema_name == "s" and good.candidates[0].include == ("a",)

    text = json.dumps(
        {
            "indexes": [
                {"table": "t", "columns": ["b"], "include": []},
                {"table": "t", "columns": ["zzz"], "include": []},
                {"table": "nope", "columns": ["a"], "include": []},
                {"table": "t", "columns": ["a; DROP TABLE t"], "include": []},
            ]
        }
    )
    mixed = output.parse(text, "s", TABLES)
    assert not mixed.valid and [c.columns for c in mixed.candidates] == [("b",)]
    assert mixed.error is not None and "zzz" in mixed.error and "nope" in mixed.error


def test_unparseable_output_is_invalid_and_empty() -> None:
    for text in ("not json", '{"index": []}', '{"indexes": 3}'):
        parsed = output.parse(text, "s", TABLES)
        assert not parsed.valid and parsed.candidates == []


def test_duplicate_suggestions_collapse() -> None:
    entry = {"table": "t", "columns": ["b"], "include": []}
    parsed = output.parse(json.dumps({"indexes": [entry, entry]}), "s", TABLES)
    assert parsed.valid and len(parsed.candidates) == 1


def test_example_ends_with_the_measured_target_in_chatml() -> None:
    from querydatabase.generator import dataset

    record = {
        "query_id": "s-0001",
        "schema": "s",
        "split": "train",
        "sql": "SELECT b FROM t WHERE a = 3",
        "features": FEATURES.model_dump(mode="json"),
        "plan": [{"Plan": {"Node Type": "Result", "Plan Rows": 1, "Total Cost": 0.0}}],
        "label": {"index": None},
    }
    e = dataset.example(record, TABLES)
    assert [m["role"] for m in e["messages"]] == ["system", "user", "assistant"]
    assert e["messages"][-1]["content"] == '{"indexes": []}'
    text = dataset.chatml(e["messages"])
    assert text.startswith("<|im_start|>system\n") and text.endswith('{"indexes": []}<|im_end|>\n')


def test_only_candidates_labelling_never_estimated_are_new() -> None:
    from querydatabase.generator.estimates import new_candidates

    known = {"schema_name": "s", "table": "t", "columns": ["a"], "include": [], "source": "rule"}
    record = {"candidates": [{"candidate": known}]}
    prediction = {
        "candidates": [known | {"source": "llm"}, known | {"columns": ["b"], "source": "llm"}]
    }
    assert [c.columns for c in new_candidates(record, prediction)] == [("b",)]
