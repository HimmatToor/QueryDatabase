import math

import pytest

from querydatabase.optimizer import costs, solve


def problem(
    serves: dict[str, dict[int, float]], sizes: list[int], writes: list[float] | None = None
) -> solve.Problem:
    """Each query takes the lowest time among the chosen indexes that serve it."""

    def read_ms(q: str, chosen: frozenset[int]) -> float:
        return min([100.0, *(serves[q][i] for i in chosen if i in serves[q])])

    return solve.Problem(
        queries=list(serves),
        weights={q: 1.0 for q in serves},
        base_ms={q: 100.0 for q in serves},
        bytes=sizes,
        write_ms=writes or [0.0] * len(sizes),
        read_ms=read_ms,
    )


def test_two_indexes_for_one_query_are_not_double_counted() -> None:
    p = problem({"q": {0: 50.0, 1: 40.0}}, [1, 1])
    assert solve.greedy(p, None) == {1}
    assert solve.exact(p, None, seed=1).chosen == {1}


def test_an_index_costing_more_in_writes_than_it_saves_is_left_out() -> None:
    p = problem({"q": {0: 50.0}, "r": {1: 90.0}}, [1, 1], writes=[0.0, 20.0])
    assert solve.greedy(p, None) == {0}
    assert solve.greedy(p.without_writes(), None) == {0, 1}


def test_exact_beats_greedy_when_the_budget_binds() -> None:
    # A saves the most alone, but B and C together save more within the budget.
    p = problem({"a": {0: 0.0}, "b": {1: 30.0}, "c": {2: 30.0}}, [6144, 5120, 5120])
    budget = 10240
    assert solve.greedy(p, budget) == {0}
    found = solve.exact(p, budget, seed=1)
    assert found.chosen == {1, 2} and found.optimal
    assert solve.objective(p, found.chosen) == pytest.approx(140.0)


def test_first_picks_take_each_querys_top_pick_within_budget() -> None:
    p = problem({"a": {0: 10.0}, "b": {1: 50.0}}, [5, 5])
    assert solve.first_picks(p, {"a": 0, "b": 1}, 5) == {0}
    assert solve.first_picks(p, {"a": 0, "b": 1}, None) == {0, 1}


def test_exponent_fit_recovers_a_power_law() -> None:
    pairs = [(r, r**0.5) for r in (0.01, 0.1, 0.5, 0.9)]
    fit = costs.fit_exponent(pairs)
    assert fit["exponent"] == pytest.approx(0.5)
    assert fit["median_abs_log_error"] == pytest.approx(0.0, abs=1e-12)
    assert costs.check(pairs, 1.0)["median_abs_log_error"] > 0


def test_calibration_pairs_use_ok_measurements_of_used_indexes() -> None:
    cand = {"schema_name": "s", "table": "t", "columns": ["a"], "include": [], "source": "rule"}
    other = cand | {"columns": ["b"]}
    record = {
        "candidates": [
            {"candidate": cand, "estimated_cost_ratio": 0.25, "used_in_hypothetical_plan": True},
            {"candidate": other, "estimated_cost_ratio": 0.5, "used_in_hypothetical_plan": False},
        ],
        "measurements": [
            {"status": "ok", "candidate": cand, "baseline_ms": [10.0], "candidate_ms": [5.0]},
            {"status": "ok", "candidate": other, "baseline_ms": [10.0], "candidate_ms": [9.0]},
        ],
    }
    assert costs.calibration_pairs([record]) == [(0.25, 0.5)]
    assert math.isclose(costs.fit_exponent([(0.25, 0.5), (0.5, 0.5**0.5)])["exponent"], 0.5)


def test_tables_may_grow_a_little_between_passes_but_nothing_else_may_change() -> None:
    from querydatabase.optimizer import run

    start = {"postgres": "18", "tables": {"t": 1000}, "indexes": ["t_pkey"]}
    assert run.same_environment(start, start | {"tables": {"t": 1050}})
    assert not run.same_environment(start, start | {"tables": {"t": 1200}})
    assert not run.same_environment(start, start | {"tables": {"t": 999}})
    assert not run.same_environment(start, start | {"indexes": []})
    assert not run.same_environment(start, start | {"postgres": "19"})
