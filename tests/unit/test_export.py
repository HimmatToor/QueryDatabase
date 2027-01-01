import json
from collections import Counter

from querydatabase.eval import metrics
from querydatabase.export import playground, write


def index(column: str, source: str = "rule") -> dict[str, object]:
    return {"schema_name": "s", "table": "t", "columns": [column], "include": [], "source": source}


def query_score(improvable: bool, hit1: bool, recommended: bool) -> metrics.QueryScore:
    return metrics.QueryScore("q", "s", improvable, hit1, hit1, 0.0, 0.0, recommended, 0)


def test_verdicts_cover_the_four_outcomes() -> None:
    assert playground.verdict(query_score(True, True, True)) == "hit"
    assert playground.verdict(query_score(True, False, False)) == "miss"
    assert playground.verdict(query_score(False, False, False)) == "no_index_needed"
    assert playground.verdict(query_score(False, False, True)) == "false_positive"


def test_featured_is_seeded_proportional_and_keeps_rare_outcomes() -> None:
    verdicts = {f"q{i:03}": "hit" for i in range(60)}
    verdicts |= {f"m{i:03}": "miss" for i in range(36)}
    verdicts |= {"fp0": "false_positive"}
    chosen = playground.featured(verdicts, seed=1, schema="s", size=12)  # type: ignore[arg-type]
    assert chosen == playground.featured(verdicts, seed=1, schema="s", size=12)  # type: ignore[arg-type]
    counts = Counter(verdicts[q] for q in chosen)
    assert counts == {"hit": 7, "miss": 4, "false_positive": 1}
    assert len(chosen) == 12


def test_featured_takes_everything_from_a_small_database() -> None:
    verdicts = {"a": "hit", "b": "miss"}
    assert playground.featured(verdicts, seed=1, schema="s") == ["a", "b"]  # type: ignore[arg-type]


def test_pool_keeps_one_entry_per_index_preferring_rule_origin() -> None:
    rule = {"candidate": index("a"), "origin": "rule"}
    record = {"candidates": [{"candidate": index("a"), "origin": "random"}, rule]}
    llm = [{"candidate": index(c, "llm"), "origin": "llm"} for c in ("a", "b")]
    pool = playground._pool(record, llm)
    found = [(e["candidate"]["columns"], e["origin"]) for e in pool]
    assert found == [(["a"], "rule"), (["b"], "llm")]


def test_measured_view_gives_medians_and_no_interval_for_failed_runs() -> None:
    ok = {
        "status": "ok",
        "baseline_ms": [10.0, 12.0, 11.0],
        "candidate_ms": [1.0, 2.0, 3.0],
        "speedup": 5.5,
        "ci_low": 4.0,
        "ci_high": 7.0,
        "index_used": True,
        "index_bytes": 8192,
        "build_ms": 5.0,
    }
    view = playground.measured_view(ok)
    assert (view.baseline_ms, view.candidate_ms, view.ci95) == (11.0, 2.0, (4.0, 7.0))
    failed = playground.measured_view(ok | {"status": "unstable"})
    assert failed.speedup is None and failed.ci95 is None and not failed.helpful


def test_schema_defines_every_exported_model() -> None:
    defs = json.loads(write.schema())
    assert {"DatabaseView", "QuerySet", "WorkloadView", "Results", "IndexCandidate"} <= set(
        defs["$defs"]
    )
