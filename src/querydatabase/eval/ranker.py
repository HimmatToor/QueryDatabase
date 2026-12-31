"""LightGBM LambdaMART ranker over a query's candidates (SPEC section 8).

Trained on measured candidates only, grouped by query, with relevance from bucketed
measured speedup. Hyperparameters and the "recommend nothing" threshold are tuned by
cross-validation that leaves whole training schemas out; validation is never used
for tuning. The model file stays local (CLAUDE.md: no weights in git).
"""

import hashlib
import json
import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np

from querydatabase.contracts import IndexCandidate
from querydatabase.eval import features
from querydatabase.eval.baselines import Method, hypopg_cost, too_fast
from querydatabase.eval.metrics import BUDGET, Outcome, balanced_score, key, outcomes, score

FOLDS = 5
GRID: dict[str, Sequence[Any]] = {
    "num_leaves": (7, 15, 31),
    "n_estimators": (100, 300),
    "min_child_samples": (20, 50),
}
FIXED: dict[str, Any] = {"learning_rate": 0.05}
THRESHOLD_QUANTILES = np.linspace(0.0, 0.98, 50)

Tables = Mapping[str, Mapping[str, Any]]  # schema -> table -> statistics


def load_tables(schemas: Iterable[str], labels_dir: Path) -> dict[str, Any]:
    return {s: json.loads((labels_dir / f"{s}.tables.json").read_text()) for s in schemas}


def relevance(o: Outcome) -> int:
    """0 not helpful, 1 helpful below 2x, 2 from 2x to 10x, 3 at least 10x."""
    if not o.helpful or o.speedup is None:
        return 0
    return 1 if o.speedup < 2.0 else 2 if o.speedup < 10.0 else 3


Rows = tuple[list[IndexCandidate], np.ndarray, list[int]]


def candidate_rows(record: dict[str, Any], tables: Tables, measured_only: bool) -> Rows:
    """Candidates, their feature matrix and relevance (-1 where unmeasured)."""
    found = outcomes(record)
    context = features.query_context(record)
    picks, rows, labels = [], [], []
    for entry in record["candidates"]:
        o = found.get(key(entry["candidate"]))
        if measured_only and (o is None or o.status == "unstable"):
            continue
        picks.append(IndexCandidate.model_validate(entry["candidate"]))
        rows.append(features.vector(record, entry, tables[record["schema"]], context))
        labels.append(-1 if o is None else relevance(o))
    matrix = np.array(rows, dtype=float).reshape(len(rows), len(features.NAMES))
    return picks, matrix, labels


def fit(
    records: Sequence[dict[str, Any]], tables: Tables, params: Mapping[str, Any], seed: int
) -> lgb.Booster:
    return fit_rows([candidate_rows(r, tables, measured_only=True) for r in records], params, seed)


def fit_rows(rows: Sequence[Rows], params: Mapping[str, Any], seed: int) -> lgb.Booster:
    xs, ys, groups = [], [], []
    for _, x, y in rows:
        if len(y):
            xs.append(x)
            ys.extend(y)
            groups.append(len(y))
    train = lgb.Dataset(
        np.vstack(xs), np.array(ys), group=groups, feature_name=list(features.NAMES)
    )
    options = dict(params)
    rounds = options.pop("n_estimators")
    settings = {
        "objective": "lambdarank",
        "seed": seed,
        "deterministic": True,
        "force_row_wise": True,
        "num_threads": 1,
        "verbose": -1,
    }
    return lgb.train(settings | FIXED | options, train, num_boost_round=rounds)


@dataclass(frozen=True)
class Scored:
    query_id: str
    schema: str
    candidates: list[IndexCandidate]
    scores: list[float]

    def picks(self, threshold: float) -> list[IndexCandidate]:
        order = np.argsort(-np.array(self.scores), kind="stable")
        return [self.candidates[i] for i in order if self.scores[i] >= threshold][:BUDGET]


def score_candidates(
    model: lgb.Booster, record: dict[str, Any], tables: Tables, measured_only: bool
) -> Scored:
    return score_rows(model, record, candidate_rows(record, tables, measured_only))


def score_rows(model: lgb.Booster, record: dict[str, Any], rows: Rows) -> Scored:
    picks, x, _ = rows
    values = [float(v) for v in np.asarray(model.predict(x))] if len(picks) else []
    if too_fast(record):
        picks, values = [], []
    return Scored(record["query_id"], record["schema"], picks, values)


def agree(
    proposed: Sequence[IndexCandidate], ranked: Sequence[IndexCandidate], strict: bool
) -> list[IndexCandidate]:
    """The ranker decides whether to recommend; the generator's picks go first.

    The ranker's picks fill the rest of the budget. With `strict`, an empty generator
    answer also means no recommendation (docs/decisions.md, phase 6 advisor).
    """
    if not ranked or (strict and not proposed):
        return []
    seen: set[Any] = set()
    picks = []
    for c in [*proposed, *ranked]:
        if c.key not in seen:
            seen.add(c.key)
            picks.append(c)
    return picks[:BUDGET]


def method(
    model: lgb.Booster, threshold: float, tables: Tables, measured_only: bool = False
) -> Method:
    def pick(record: dict[str, Any]) -> list[IndexCandidate]:
        return score_candidates(model, record, tables, measured_only).picks(threshold)

    return pick


def best_threshold(
    scored: Sequence[Scored], records: Sequence[dict[str, Any]]
) -> tuple[float, float]:
    """Threshold on the top score that maximises the balanced score, and that score."""
    measured = {r["query_id"]: outcomes(r) for r in records}
    tops = [max(s.scores) for s in scored if s.scores]
    options = [-np.inf, *np.quantile(tops, THRESHOLD_QUANTILES)] if tops else [-np.inf]
    best = (-np.inf, -1.0)
    for t in options:
        value = balanced_score(
            [score(s.query_id, s.schema, s.picks(t), measured[s.query_id]) for s in scored]
        )
        if value > best[1]:
            best = (float(t), value)
    return best


def schema_folds(schemas: Iterable[str], seed: int, folds: int = FOLDS) -> dict[str, int]:
    names = sorted(set(schemas))
    random.Random(f"folds:{seed}").shuffle(names)
    return {s: i % folds for i, s in enumerate(names)}


def tune(
    records: Sequence[dict[str, Any]], tables: Tables, seed: int, folds: int = FOLDS
) -> dict[str, Any]:
    """Leave-schemas-out cross-validation over GRID; thresholds from out-of-fold scores."""
    fold_of = schema_folds((r["schema"] for r in records), seed, folds)
    rows = {r["query_id"]: candidate_rows(r, tables, measured_only=True) for r in records}
    trials: list[dict[str, Any]] = []
    for values in product(*GRID.values()):
        params = dict(zip(GRID, values, strict=True))
        scored: list[Scored] = []
        for fold in range(folds):
            train = [rows[r["query_id"]] for r in records if fold_of[r["schema"]] != fold]
            held = [r for r in records if fold_of[r["schema"]] == fold]
            model = fit_rows(train, params, seed)
            scored += [score_rows(model, r, rows[r["query_id"]]) for r in held]
        threshold, value = best_threshold(scored, records)
        trials.append({"params": params, "threshold": threshold, "balanced_score": value})
    best = max(trials, key=lambda t: t["balanced_score"])
    return {"folds": fold_of, "trials": trials, "best": best}


def tune_hypopg(
    records: Sequence[dict[str, Any]],
    ratios: Sequence[float] = tuple(np.arange(0.3, 0.96, 0.05)),
) -> dict[str, Any]:
    """The HypoPG baseline's ratio cut-off, tuned on the same objective and records."""
    measured = [(r, outcomes(r)) for r in records]
    trials: list[dict[str, Any]] = []
    for ratio in ratios:
        pick = hypopg_cost(float(ratio))
        value = balanced_score([score(r["query_id"], r["schema"], pick(r), m) for r, m in measured])
        trials.append({"max_ratio": round(float(ratio), 2), "balanced_score": value})
    return {"trials": trials, "best": max(trials, key=lambda t: t["balanced_score"])}


def save(model: lgb.Booster, path: Path) -> str:
    """Write the model locally and return its sha256."""
    path.parent.mkdir(parents=True, exist_ok=True)
    model.save_model(str(path))
    return hashlib.sha256(path.read_bytes()).hexdigest()
