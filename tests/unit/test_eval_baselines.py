from typing import Any

from querydatabase.eval import baselines


def candidate(column: str, origin: str, ratio: float, used: bool = True) -> dict[str, Any]:
    index = {"schema_name": "s", "table": "t", "columns": [column], "include": []}
    return {
        "candidate": index | {"source": "rule"},
        "origin": origin,
        "estimated_cost_ratio": ratio,
        "used_in_hypothetical_plan": used,
    }


RECORD: dict[str, Any] = {
    "query_id": "s-0001",
    "probe_ms": 50.0,
    "candidates": [
        candidate("a", "rule", 0.95),
        candidate("b", "rule", 0.3),
        candidate("c", "random", 0.1),
        candidate("d", "rule", 0.2, used=False),
        candidate("e", "rule", 0.5),
        candidate("f", "random", 0.4),
    ],
    "measurements": [{"candidate": candidate(x, "rule", 0)["candidate"]} for x in "abcd"],
}


def columns(picks: list[Any]) -> list[str]:
    return [p.columns[0] for p in picks]


def test_rules_keep_rule_order_and_skip_random_variations() -> None:
    assert columns(baselines.rules_only(RECORD)) == ["a", "b", "d"]


def test_hypopg_orders_by_estimate_among_used_and_cheaper_plans() -> None:
    assert columns(baselines.hypopg_cost()(RECORD)) == ["c", "b", "f"]
    assert columns(baselines.hypopg_cost(0.25)(RECORD)) == ["c"]


def test_random_draws_from_measured_candidates_reproducibly() -> None:
    first = baselines.random_measured(1)(RECORD)
    assert len(first) == 3 and set(columns(first)) <= set("abcd")
    assert first == baselines.random_measured(1)(RECORD)


def test_queries_under_5_ms_get_no_recommendation() -> None:
    fast = RECORD | {"probe_ms": 3.0}
    for method in (baselines.rules_only, baselines.hypopg_cost(), baselines.random_measured(0)):
        assert method(fast) == []
    assert baselines.no_index(RECORD) == []
