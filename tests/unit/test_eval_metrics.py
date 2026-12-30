import math

import pytest

from querydatabase.contracts import IndexCandidate
from querydatabase.eval.metrics import (
    Outcome,
    outcome,
    outcomes,
    paired_difference,
    score,
    summarize,
)


def index(column: str) -> IndexCandidate:
    return IndexCandidate(schema_name="s", table="t", columns=(column,), source="rule")


def measurement(column: str, speedup: float, base: float = 100.0) -> dict[str, object]:
    return {
        "candidate": index(column).model_dump(mode="json"),
        "status": "ok",
        "baseline_ms": [base] * 14,
        "candidate_ms": [base / speedup] * 7,
        "speedup": speedup,
        "ci_low": speedup * 0.9,
        "ci_high": speedup * 1.1,
    }


A, B, C = index("a"), index("b"), index("c")
MEASURED = {A.key: Outcome("ok", 4.0, True), B.key: Outcome("ok", 2.0, True)}


def test_outcome_uses_the_labelling_definition_of_helpful() -> None:
    assert outcome(measurement("a", 2.0)).helpful
    assert not outcome(measurement("a", 1.1)).helpful
    assert not outcome(measurement("a", 3.0, base=4.0)).helpful  # saves under 5 ms
    failed: dict[str, object] = {
        "candidate": A.model_dump(mode="json"),
        "status": "candidate_timeout",
        "baseline_ms": [],
        "candidate_ms": [],
        "speedup": None,
        "ci_low": None,
    }
    assert outcome(failed) == Outcome("candidate_timeout", None, False)


def test_labelling_measurements_win_over_extra_ones() -> None:
    record = {"measurements": [measurement("a", 2.0)]}
    found = outcomes(record, [measurement("a", 9.0), measurement("b", 3.0)])
    assert found[A.key].speedup == 2.0 and found[B.key].speedup == 3.0


def test_best_first_pick_has_no_regret() -> None:
    s = score("q", "s", [A, B], MEASURED)
    assert s.improvable and s.hit1 and s.hit3 and s.regret == 0.0 and s.unknown == 0


def test_second_best_pick_loses_part_of_the_saving() -> None:
    s = score("q", "s", [B], MEASURED)
    assert s.hit1 and s.regret == pytest.approx(1 - 0.5 / 0.75)
    assert s.log_shortfall == pytest.approx(math.log(2.0))


def test_unmeasured_pick_is_unknown_and_never_a_hit() -> None:
    s = score("q", "s", [C, A], MEASURED)
    assert not s.hit1 and s.hit3 and s.unknown == 1 and s.regret == 1.0


def test_picks_beyond_the_budget_are_ignored() -> None:
    assert not score("q", "s", [C, C, C, A], MEASURED).hit3


def test_recommending_nothing_on_an_unimprovable_query_is_correct() -> None:
    none_helpful = {A.key: Outcome("ok", 1.05, False)}
    assert not score("q", "s", [], none_helpful).recommended
    assert score("q", "s", [A], none_helpful).recommended


def test_summary_rates_and_intervals() -> None:
    unimprovable = {A.key: Outcome("ok", 1.0, False)}
    scores = [score(f"h{i}", "s", [A], MEASURED) for i in range(6)]
    scores += [score(f"m{i}", "s", [], MEASURED) for i in range(2)]
    scores += [score(f"u{i}", "s", [A] if i == 0 else [], unimprovable) for i in range(4)]
    s = summarize(scores, seed=1)
    assert s["queries"] == 12 and s["improvable"] == 8
    assert s["hit_at_1"]["value"] == 0.75 and s["regret"]["value"] == 0.25
    assert s["false_positive_rate"]["value"] == 0.25
    assert s["balanced_score"]["value"] == pytest.approx(0.5 * 0.75 + 0.5 * 0.75)
    assert s["speedup_shortfall"]["value"] == pytest.approx(4.0 ** (2 / 8))
    low, high = s["hit_at_1"]["ci95"]
    assert low <= 0.75 <= high
    assert summarize(scores, seed=1) == s  # seeded


def test_paired_difference_needs_matching_queries() -> None:
    a = [score(f"q{i}", "s", [A], MEASURED) for i in range(5)]
    b = [score(f"q{i}", "s", [B], MEASURED) for i in range(5)]
    d = paired_difference(a, b, seed=0)
    assert d["hit_at_1"]["value"] == 0.0 and d["regret"]["value"] < 0
    with pytest.raises(ValueError):
        paired_difference(a, b[:4], seed=0)
