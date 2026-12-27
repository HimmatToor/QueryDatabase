from querydatabase.candidates.validator import Estimate, columns_exist, dedupe
from querydatabase.contracts import IndexCandidate


def candidate(source: str = "rule", **fields: object) -> IndexCandidate:
    return IndexCandidate.model_validate(
        {"table": "orders", "columns": ["customer_id"], "source": source} | fields
    )


def test_dedupe_merges_sources() -> None:
    result = dedupe([candidate("rule"), candidate("llm"), candidate("rule", columns=["status"])])
    assert [(c.columns, c.source) for c in result] == [
        (("customer_id",), "both"),
        (("status",), "rule"),
    ]


def test_dedupe_keeps_same_source_once() -> None:
    assert [c.source for c in dedupe([candidate("llm"), candidate("llm")])] == ["llm"]


def test_columns_exist() -> None:
    catalog = {"orders": {"customer_id": "int", "total": "numeric"}}
    assert columns_exist(candidate(include=["total"]), catalog)
    assert not columns_exist(candidate(columns=["nope"]), catalog)
    assert not columns_exist(candidate(table="missing"), catalog)


def test_worth_measuring_needs_use_and_cost_reduction() -> None:
    c = candidate()
    assert Estimate(c, base_cost=100.0, cost=50.0, used=True).worth_measuring
    assert not Estimate(c, base_cost=100.0, cost=95.0, used=True).worth_measuring
    assert not Estimate(c, base_cost=100.0, cost=50.0, used=False).worth_measuring
    assert Estimate(c, base_cost=0.0, cost=0.0, used=True).cost_ratio == 1.0
