"""Build the evaluation report: tune on train, score every method on one split.

Picks are written next to the extra measurements so `eval --measure-missing` can
measure the ones nobody measured. Every number in the report comes from measured
outcomes; HypoPG estimates appear only as inputs.
"""

import json
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import lightgbm as lgb

from querydatabase import advisor
from querydatabase.contracts import IndexCandidate
from querydatabase.datagen.label import read_records
from querydatabase.eval import baselines, data, dexter, features, ranker
from querydatabase.eval.metrics import (
    BUDGET,
    QueryScore,
    key,
    outcomes,
    paired_difference,
    score,
    summarize,
)

EVAL_DIR = Path("data/eval")
MODEL_PATH = Path("models/ranker.txt")
# Phase 5 questions: does fine-tuning help, what does quantization cost, does the
# generator add to the ranker. A pair is reported only when both methods exist.
PAIRS = (
    ("ranker", "hypopg_cost_tuned"),
    ("ranker", "hypopg_cost"),
    ("generator_finetuned_q4", "generator_base_q4"),
    ("generator_finetuned_f16", "generator_finetuned_q4"),
    ("generator_finetuned_q4", "ranker"),
    ("pipeline_finetuned_q4", "pipeline_base_q4"),
    ("pipeline_finetuned_q4", "ranker"),
    ("gated_finetuned_q4", "ranker"),
    ("gated_finetuned_q4", "generator_finetuned_q4"),
    ("gated_strict_finetuned_q4", "gated_finetuned_q4"),
    ("gated_strict_finetuned_q4", "ranker"),
    ("gated_strict_finetuned_q4", "generator_finetuned_q4"),
    # The frozen advisor (config/advisor.json): baselines and ablations.
    ("advisor", "hypopg_cost_tuned"),
    ("advisor", "hypopg_cost"),
    ("advisor", "dexter"),
    ("advisor", "rules_only"),
    ("advisor", "ranker"),  # without the LLM
    ("advisor", "generator_finetuned_q4"),  # without the ranker
    ("advisor", "gated_strict_base_q4"),  # untuned generator in the same pipeline
)


def extra_path(split: str, eval_dir: Path = EVAL_DIR) -> Path:
    return eval_dir / f"{split}_extra_measurements.jsonl"


def picks_path(split: str, eval_dir: Path = EVAL_DIR) -> Path:
    return eval_dir / f"{split}_picks.json"


def dexter_path(split: str, eval_dir: Path = EVAL_DIR) -> Path:
    return eval_dir / f"{split}_dexter.jsonl"


def generator_path(split: str, name: str, eval_dir: Path = EVAL_DIR) -> Path:
    return eval_dir / f"{split}_generator_{name}.jsonl"


def estimates_path(split: str, name: str, eval_dir: Path = EVAL_DIR) -> Path:
    return eval_dir / f"{split}_generator_{name}_estimates.jsonl"


def pipeline_methods(
    split: str, eval_dir: Path, model: Any, threshold: float, tables: ranker.Tables
) -> dict[str, baselines.Method]:
    """Rules plus generator candidates, ordered by the ranker (one method per generator)."""
    methods: dict[str, baselines.Method] = {}
    for path in sorted(eval_dir.glob(f"{split}_generator_*_estimates.jsonl")):
        name = path.stem.removeprefix(f"{split}_generator_").removesuffix("_estimates")
        extra = {r["query_id"]: r["entries"] for r in read_records(path)}
        rank = ranker.method(model, threshold, tables)

        def pick(
            record: dict[str, Any],
            extra: dict[str, Any] = extra,
            rank: baselines.Method = rank,
        ) -> list[IndexCandidate]:
            entries = extra.get(record["query_id"], [])
            return rank(record | {"candidates": [*record["candidates"], *entries]})

        methods[f"pipeline_{name}"] = pick
    return methods


def gated(
    generator: baselines.Method, pipeline: baselines.Method, strict: bool
) -> baselines.Method:
    def pick(record: dict[str, Any]) -> list[IndexCandidate]:
        return ranker.agree(generator(record), pipeline(record), strict)

    return pick


def gated_methods(methods: Mapping[str, baselines.Method]) -> dict[str, baselines.Method]:
    out = {}
    for name in methods:
        if not name.startswith("generator_"):
            continue
        model = name.removeprefix("generator_")
        pipeline = methods.get(f"pipeline_{model}")
        if pipeline is not None:
            out[f"gated_{model}"] = gated(methods[name], pipeline, strict=False)
            out[f"gated_strict_{model}"] = gated(methods[name], pipeline, strict=True)
    return out


def advisor_method(
    split: str, eval_dir: Path, tables: ranker.Tables, config_path: Path = advisor.CONFIG_PATH
) -> baselines.Method:
    """The frozen advisor: config/advisor.json's ranker, threshold and generator answers."""
    raw = json.loads(config_path.read_text())
    config = advisor.Config.load(config_path)
    if advisor.sha256(config.ranker_path) != config.ranker_sha256:
        raise ValueError(f"{config.ranker_path} does not match config/advisor.json")
    model = lgb.Booster(model_file=str(config.ranker_path))
    name = raw["generator"]["predictions"]
    generators, _ = generator_methods(split, eval_dir)
    pipeline = pipeline_methods(split, eval_dir, model, config.threshold, tables)
    return gated(generators[f"generator_{name}"], pipeline[f"pipeline_{name}"], config.strict)


def extra_by_query(path: Path) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for m in read_records(path):
        found[m["query_id"]].append(m)
    return found


def dexter_status(path: Path) -> dict[str, Any]:
    latest = {r["query_id"]: r for r in read_records(path)}
    return {
        "image": dexter.IMAGE,
        "status": dict(Counter(r["status"] for r in latest.values())),
        "queries_with_suggestions": sum(bool(r["indexes"]) for r in latest.values()),
    }


def dexter_method(path: Path) -> baselines.Method | None:
    """Dexter's cached suggestions, or None if `eval --dexter` has not run."""
    suggestions = {r["query_id"]: r for r in read_records(path)}  # last line per query wins
    if not suggestions:
        return None

    def pick(record: dict[str, Any]) -> list[IndexCandidate]:
        if baselines.too_fast(record):
            return []
        found = suggestions.get(record["query_id"])
        if found is None or found["status"] != "ok":
            return []
        return [IndexCandidate.model_validate(c) for c in found["indexes"]][:BUDGET]

    return pick


def generator_methods(
    split: str, eval_dir: Path
) -> tuple[dict[str, baselines.Method], dict[str, Any]]:
    """A method per prediction file, plus valid-output rate, latency and memory per model."""
    methods: dict[str, baselines.Method] = {}
    stats: dict[str, Any] = {}
    for path in sorted(eval_dir.glob(f"{split}_generator_*.jsonl")):
        if path.stem.endswith("_estimates"):
            continue
        name = path.stem.removeprefix(f"{split}_generator_")
        lines = {r["query_id"]: r for r in read_records(path)}

        def pick(record: dict[str, Any], lines: dict[str, Any] = lines) -> list[IndexCandidate]:
            line = lines.get(record["query_id"])
            if line is None or baselines.too_fast(record):
                return []
            return [IndexCandidate.model_validate(c) for c in line["candidates"]][:BUDGET]

        methods[f"generator_{name}"] = pick
        seconds = sorted(r["seconds"] for r in lines.values())
        stats[name] = {
            "predictions": len(lines),
            "valid_output_rate": sum(r["valid"] for r in lines.values()) / len(lines),
            "latency_s": {
                "p50": seconds[len(seconds) // 2],
                "p95": seconds[min(len(seconds) - 1, int(0.95 * len(seconds)))],
            },
            "peak_rss_mb": max(r["peak_rss_mb"] for r in lines.values()),
            "finish_reasons": dict(Counter(r["finish_reason"] for r in lines.values())),
        }
    return methods, stats


def _scores(
    records: Sequence[dict[str, Any]],
    picks: Mapping[str, list[IndexCandidate]],
    extra: Mapping[str, list[dict[str, Any]]],
) -> list[QueryScore]:
    return [
        score(
            r["query_id"],
            r["schema"],
            picks[r["query_id"]],
            outcomes(r, extra.get(r["query_id"], [])),
        )
        for r in records
    ]


def comparisons(scores: Mapping[str, Sequence[QueryScore]], seed: int) -> dict[str, Any]:
    return {
        f"{a}_minus_{b}": paired_difference(scores[a], scores[b], seed)
        for a, b in PAIRS
        if a in scores and b in scores
    }


def dataset(schema: str) -> str:
    """The dataset a schema belongs to: synthetic, job or stackexchange (SPEC section 10)."""
    return "synthetic" if schema.startswith("syn_") else schema


def _group(scores: Sequence[QueryScore], by: Callable[[str], str]) -> dict[str, list[QueryScore]]:
    groups: dict[str, list[QueryScore]] = defaultdict(list)
    for s in scores:
        groups[by(s.schema)].append(s)
    return dict(sorted(groups.items()))


def comparisons_by_dataset(scores: Mapping[str, Sequence[QueryScore]], seed: int) -> dict[str, Any]:
    grouped = {m: _group(rows, dataset) for m, rows in scores.items()}
    names = sorted({name for groups in grouped.values() for name in groups})
    return {
        name: comparisons({m: groups.get(name, []) for m, groups in grouped.items()}, seed)
        for name in names
    }


def _summaries(scores: Sequence[QueryScore], seed: int) -> dict[str, Any]:
    return {
        "all": summarize(scores, seed),
        "by_dataset": {n: summarize(rows, seed) for n, rows in _group(scores, dataset).items()},
        "by_schema": {n: summarize(rows, seed) for n, rows in _group(scores, str).items()},
    }


def build(
    split: str, seed: int, labels_dir: Path = data.LABELS_DIR, eval_dir: Path = EVAL_DIR
) -> dict[str, Any]:
    if split == "train":
        raise ValueError("methods are tuned on train; evaluate on validation (or test in phase 6)")
    train = data.load("train", labels_dir)
    records = data.load(split, labels_dir)
    tables = ranker.load_tables({r["schema"] for r in [*train, *records]}, labels_dir)

    hypopg_tuning = ranker.tune_hypopg(train)
    ranker_tuning = ranker.tune(train, tables, seed)
    best = ranker_tuning["best"]
    model = ranker.fit(train, tables, best["params"], seed)
    model_sha = ranker.save(model, MODEL_PATH)

    methods: dict[str, baselines.Method] = {
        "no_index": baselines.no_index,
        "random_measured": baselines.random_measured(seed),
        "rules_only": baselines.rules_only,
        "hypopg_cost": baselines.hypopg_cost(),
        "hypopg_cost_tuned": baselines.hypopg_cost(hypopg_tuning["best"]["max_ratio"]),
        "ranker": ranker.method(model, best["threshold"], tables),
        "ranker_measured_pool": ranker.method(model, best["threshold"], tables, True),
    }
    dexter_pick = dexter_method(dexter_path(split, eval_dir))
    if dexter_pick is not None:
        methods["dexter"] = dexter_pick

    generators, generator_stats = generator_methods(split, eval_dir)
    methods |= generators
    methods |= pipeline_methods(split, eval_dir, model, best["threshold"], tables)
    methods |= gated_methods(methods)
    served = json.loads(advisor.CONFIG_PATH.read_text())["generator"]["predictions"]
    if generator_path(split, served, eval_dir).exists():
        methods["advisor"] = advisor_method(split, eval_dir, tables)

    picks = {name: {r["query_id"]: f(r) for r in records} for name, f in methods.items()}
    _write_picks(picks_path(split, eval_dir), records, picks)
    extra = extra_by_query(extra_path(split, eval_dir))
    scores = {name: _scores(records, p, extra) for name, p in picks.items()}

    return {
        "split": split,
        "seed": seed,
        "budget": BUDGET,
        "queries": len(records),
        "extra_measurements": sum(len(v) for v in extra.values()),
        "methods": {name: _summaries(s, seed) for name, s in scores.items()},
        "generators": generator_stats,
        "dexter": dexter_status(dexter_path(split, eval_dir)) if dexter_pick else "not run",
        "comparisons": comparisons(scores, seed),
        "comparisons_by_dataset": comparisons_by_dataset(scores, seed),
        "tuning": {
            "objective": "0.5 * hit@1 + 0.5 * (1 - false-positive rate), on train",
            "hypopg": hypopg_tuning,
            "ranker": ranker_tuning,
        },
        "ranker": {
            "params": best["params"] | ranker.FIXED,
            "threshold": best["threshold"],
            "features": list(features.NAMES),
            "feature_importance_gain": dict(
                zip(
                    features.NAMES,
                    (float(v) for v in model.feature_importance("gain")),
                    strict=True,
                )
            ),
            "model_sha256": model_sha,
            "model_path": str(MODEL_PATH),
            "train_queries": len(train),
        },
    }


def _write_picks(
    path: Path,
    records: Sequence[dict[str, Any]],
    picks: Mapping[str, Mapping[str, list[IndexCandidate]]],
) -> None:
    """Per query: its schema and the union of all methods' picks within the budget."""
    out = {}
    for r in records:
        union: dict[Any, IndexCandidate] = {}
        for by_query in picks.values():
            for c in by_query[r["query_id"]][:BUDGET]:
                union.setdefault(key(c), c)
        out[r["query_id"]] = {
            "schema": r["schema"],
            "picks": [c.model_dump(mode="json") for c in union.values()],
        }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1) + "\n")
