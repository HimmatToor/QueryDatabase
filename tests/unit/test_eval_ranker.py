import math
import random
from typing import Any

import numpy as np
import pytest

from querydatabase.eval import features, ranker
from querydatabase.eval.metrics import Outcome

TABLES = {
    "s": {
        "t": {
            "rows": 100_000.0,
            "columns": {
                "a": {"type": "integer", "distinct": 1000.0, "null_frac": 0.0, "correlation": -0.5},
                "b": {"type": "date", "distinct": 365.0, "null_frac": 0.1, "correlation": None},
                "c": {"type": "text", "distinct": 5.0, "null_frac": 0.0, "correlation": 0.1},
            },
            "indexes": [["c"]],
        }
    }
}
PLAN = [
    {
        "Plan": {
            "Node Type": "Aggregate",
            "Plan Rows": 1,
            "Total Cost": 120.0,
            "Actual Total Time": 40.0,
            "Actual Loops": 1,
            "Plans": [
                {
                    "Node Type": "Seq Scan",
                    "Relation Name": "t",
                    "Plan Rows": 100,
                    "Total Cost": 100.0,
                    "Actual Total Time": 30.0,
                    "Actual Loops": 1,
                    "Rows Removed by Filter": 99_900,
                }
            ],
        },
        "Execution Time": 40.0,
    }
]


def entry(columns: list[str], ratio: float, origin: str = "rule", **kw: Any) -> dict[str, Any]:
    index = {"schema_name": "s", "table": "t", "columns": columns, "include": kw.get("include", [])}
    return {
        "candidate": index | {"source": "rule"},
        "origin": origin,
        "estimated_cost_ratio": ratio,
        "used_in_hypothetical_plan": kw.get("used", True),
    }


def measurement(e: dict[str, Any], speedup: float) -> dict[str, Any]:
    return {
        "candidate": e["candidate"],
        "status": "ok",
        "baseline_ms": [40.0] * 14,
        "candidate_ms": [40.0 / speedup] * 7,
        "speedup": speedup,
        "ci_low": speedup * 0.95,
        "ci_high": speedup * 1.05,
    }


def record(i: int, schema: str = "s", good_ratio: float = 0.2) -> dict[str, Any]:
    good = entry(["a", "b"], good_ratio)
    bad = entry(["c"], 0.15, origin="random")  # HypoPG likes it, measurement does not
    meh = entry(["b"], 0.6)
    return {
        "query_id": f"{schema}-{i:04d}",
        "schema": schema,
        "probe_ms": 40.0,
        "plan": PLAN,
        "features": {
            "tables": [
                {
                    "schema_name": "s",
                    "table": "t",
                    "equality": ["a"],
                    "range": ["b"],
                    "join": [],
                    "group_by": [],
                    "order_by": [],
                    "referenced": ["a", "b"],
                }
            ]
        },
        "candidates": [good, bad, meh, entry(["a"], 1.0, used=False)],
        "measurements": [measurement(good, 12.0), measurement(bad, 1.0), measurement(meh, 1.5)],
    }


def named(values: list[float]) -> dict[str, float]:
    return dict(zip(features.NAMES, values, strict=True))


def test_features_describe_order_selectivity_and_plan_share() -> None:
    r = record(0)
    context = features.query_context(r)
    good = named(features.vector(r, r["candidates"][0], TABLES["s"], context))
    assert good["equality_then_range"] == 1.0 and good["equality_prefix"] == 1.0
    assert good["predicate_coverage"] == 1.0 and good["covers_query"] == 1.0
    assert good["leading_selectivity"] == pytest.approx(1 / 1000)
    assert good["leading_abs_correlation"] == 0.5
    assert good["hypopg_rank"] == 1.0  # the c index has a lower estimate
    assert good["table_plan_share"] == pytest.approx(30 / 40) and good["table_seq_scanned"] == 1
    assert good["log_estimated_index_bytes"] == pytest.approx(math.log1p(100_000 * (4 + 4 + 16)))

    reversed_order = entry(["b", "a"], 0.3)
    bad = named(features.vector(r, reversed_order, TABLES["s"], context))
    assert bad["equality_then_range"] == 0.0 and bad["leading_is_range"] == 1.0
    assert math.isnan(bad["leading_abs_correlation"])

    unused = named(features.vector(r, r["candidates"][3], TABLES["s"], context))
    assert unused["hypopg_used"] == 0.0 and math.isnan(unused["hypopg_ratio_above_best"])
    assert (
        named(features.vector(r, r["candidates"][1], TABLES["s"], context))[
            "leading_already_indexed"
        ]
        == 1.0
    )


def test_relevance_buckets() -> None:
    assert ranker.relevance(Outcome("ok", 1.1, False)) == 0
    assert ranker.relevance(Outcome("ok", 1.5, True)) == 1
    assert ranker.relevance(Outcome("ok", 5.0, True)) == 2
    assert ranker.relevance(Outcome("ok", 10.0, True)) == 3


def test_training_rows_are_measured_candidates_only() -> None:
    picks, x, y = ranker.candidate_rows(record(0), TABLES, measured_only=True)
    assert len(picks) == 3 and x.shape == (3, len(features.NAMES)) and y == [3, 0, 1]
    picks, _, y = ranker.candidate_rows(record(0), TABLES, measured_only=False)
    assert len(picks) == 4 and y[-1] == -1


def records(count: int) -> list[dict[str, Any]]:
    rng = random.Random(0)
    return [record(i, f"s{i % 4}", good_ratio=rng.uniform(0.2, 0.5)) for i in range(count)]


PARAMS = {"num_leaves": 3, "n_estimators": 20, "min_child_samples": 1}


def test_ranker_learns_measured_order_over_hypopg_order_and_is_seeded() -> None:
    train = records(40)
    tables = {f"s{i}": TABLES["s"] for i in range(4)}
    model = ranker.fit(train, tables, PARAMS, seed=1)
    scored = ranker.score_candidates(model, train[0], tables, measured_only=False)
    assert scored.picks(-np.inf)[0].columns == ("a", "b")
    again = ranker.score_candidates(
        ranker.fit(train, tables, PARAMS, seed=1), train[0], tables, False
    )
    assert again.scores == scored.scores
    assert scored.picks(max(scored.scores) + 1) == []  # threshold means recommend nothing


def test_folds_keep_each_schema_together() -> None:
    folds = ranker.schema_folds([f"s{i}" for i in range(7)] * 3, seed=3, folds=3)
    assert sorted(folds) == [f"s{i}" for i in range(7)]
    assert set(folds.values()) == {0, 1, 2}


def test_tuning_reports_every_trial(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ranker, "GRID", {k: (v,) for k, v in PARAMS.items()})
    tables = {f"s{i}": TABLES["s"] for i in range(4)}
    result = ranker.tune(records(24), tables, seed=0, folds=2)
    assert len(result["trials"]) == 1 and result["best"]["balanced_score"] > 0.5
