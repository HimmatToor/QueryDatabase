"""Playground data: featured queries with plan, findings, candidates and measurements.

Queries are a seeded sample stratified by the advisor's verdict (hit, miss, no index
needed, false positive) in proportion to how often each occurs, so the featured set
shows the advisor's failures at their real rate instead of its best cases.
"""

import json
import random
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np

from querydatabase import advisor
from querydatabase.analyzer.plan import parse_plan
from querydatabase.candidates.ddl import create_index
from querydatabase.contracts import IndexCandidate, PlanFinding
from querydatabase.datagen.label import read_records
from querydatabase.eval import data, ranker, report
from querydatabase.eval.metrics import Key, QueryScore, key, outcome, outcomes, score
from querydatabase.export.models import (
    CandidateView,
    DatabaseView,
    Measured,
    QuerySet,
    QueryView,
    TableView,
    Verdict,
)

PER_DATABASE = 12
ORIGIN_ORDER = {"rule": 0, "random": 1, "llm": 2}  # as the advisor dedupes its pool

JOB_ATTRIBUTION = (
    "Queries from the Join Order Benchmark (Leis et al., VLDB 2015) over the IMDB dataset. "
    "Query text and plans only: no IMDB data is published."
)
STACKEXCHANGE_ATTRIBUTION = (
    "Data from the dba.stackexchange.com data dump (April 2024), licensed CC BY-SA 4.0."
)


def verdict(s: QueryScore) -> Verdict:
    if s.improvable:
        return "hit" if s.hit1 else "miss"
    return "false_positive" if s.recommended else "no_index_needed"


def featured(
    verdicts: Mapping[str, Verdict], seed: int, schema: str, size: int = PER_DATABASE
) -> list[str]:
    """Seeded sample stratified by verdict: largest-remainder shares, at least one each."""
    groups: dict[str, list[str]] = defaultdict(list)
    for query_id, verdict_ in sorted(verdicts.items()):
        groups[verdict_].append(query_id)
    total = len(verdicts)
    size = min(size, total)
    share = {v: size * len(ids) / total for v, ids in groups.items()}
    quotas = {v: max(1, int(x)) for v, x in share.items()}
    for v in sorted(groups, key=lambda v: -(share[v] % 1)):
        if sum(quotas.values()) >= size:
            break
        if quotas[v] < len(groups[v]):
            quotas[v] += 1
    rng = random.Random(f"export:{seed}:{schema}")
    picked = [q for v in sorted(groups) for q in rng.sample(groups[v], quotas[v])]
    return sorted(picked)


def _runs(values: Sequence[float]) -> list[float]:
    return [round(float(v), 3) for v in values]


def measured_view(m: Mapping[str, Any]) -> Measured:
    ok = m["status"] == "ok"
    return Measured(
        status=m["status"],
        baseline_ms=float(np.median(m["baseline_ms"])) if m["baseline_ms"] else None,
        candidate_ms=float(np.median(m["candidate_ms"])) if m["candidate_ms"] else None,
        speedup=m["speedup"] if ok else None,
        ci95=(m["ci_low"], m["ci_high"]) if ok and m["ci_low"] is not None else None,
        helpful=outcome(m).helpful,
        index_used=m["index_used"],
        index_bytes=m["index_bytes"],
        build_ms=m["build_ms"],
        baseline_runs=_runs(m["baseline_ms"]),
        candidate_runs=_runs(m["candidate_ms"]),
    )


def _pool(record: Mapping[str, Any], llm_entries: Sequence[Mapping[str, Any]]) -> list[Any]:
    """Estimated candidates, one per key, keeping the advisor's origin preference."""
    best: dict[Key, Mapping[str, Any]] = {}
    for entry in [*record["candidates"], *llm_entries]:
        k = key(entry["candidate"])
        if k not in best or ORIGIN_ORDER[entry["origin"]] < ORIGIN_ORDER[best[k]["origin"]]:
            best[k] = entry
    return list(best.values())


def query_view(
    record: dict[str, Any],
    picks: Sequence[IndexCandidate],
    llm: Sequence[IndexCandidate],
    llm_entries: Sequence[Mapping[str, Any]],
    extra: Sequence[Mapping[str, Any]],
    model: lgb.Booster,
    threshold: float,
    tables: ranker.Tables,
) -> QueryView:
    pool = _pool(record, llm_entries)
    scored = ranker.score_candidates(
        model, record | {"candidates": [*record["candidates"], *llm_entries]}, tables, False
    )
    scores = {c.key: s for c, s in zip(scored.candidates, scored.scores, strict=True)}
    found = {key(m["candidate"]): m for m in extra} | {
        key(m["candidate"]): m for m in record["measurements"]
    }
    rank = {p.key: i for i, p in enumerate(picks, 1)}
    llm_keys = {c.key for c in llm}

    views = []
    for entry in pool:
        c = IndexCandidate.model_validate(entry["candidate"])
        views.append(
            CandidateView(
                index=c,
                ddl=create_index(c).as_string(),
                origin=entry["origin"],
                proposed_by_llm=c.key in llm_keys,
                estimated_cost_ratio=entry["estimated_cost_ratio"],
                used_in_hypothetical_plan=entry["used_in_hypothetical_plan"],
                ranker_score=scores.get(c.key),
                recommended_rank=rank.get(c.key),
                measured=measured_view(found[c.key]) if c.key in found else None,
            )
        )
    views.sort(
        key=lambda v: (
            v.recommended_rank or len(picks) + 1,
            -(v.ranker_score if v.ranker_score is not None else -np.inf),
        )
    )
    measured_outcomes = outcomes(record, extra)
    s = score(record["query_id"], record["schema"], picks, measured_outcomes)
    helpful = [o.speedup for o in measured_outcomes.values() if o.helpful and o.speedup]
    return QueryView(
        id=record["query_id"],
        database_id=record["schema"],
        sql=record["sql"],
        shape=record["shape"],
        plan=parse_plan(record["plan"]),
        findings=[PlanFinding.model_validate(f) for f in record["findings"]],
        candidates=views,
        llm_output=list(llm),
        ranker_threshold=threshold,
        improvable=s.improvable,
        best_speedup=max(helpful, default=None),
        verdict=verdict(s),
    )


def database_view(schema: str, tables: Mapping[str, Any], queries: list[str]) -> DatabaseView:
    dataset = report.dataset(schema)
    if dataset == "synthetic":
        domain = schema.removeprefix("syn_").replace("_", " ")
        name = f"{domain.title()} (synthetic)"
        description = (
            f"A generated {domain} schema with realistic skew and correlations. Held out: "
            "no model saw this schema during training or tuning."
        )
        attribution = None
    elif dataset == "job":
        name = "Join Order Benchmark"
        description = "Many-way joins over correlated real data: the hardest set here."
        attribution = JOB_ATTRIBUTION
    else:
        name = "Stack Exchange (DBA)"
        description = "Posts, comments, votes and users from a real Q&A site."
        attribution = STACKEXCHANGE_ATTRIBUTION
    return DatabaseView(
        id=schema,
        name=name,
        dataset=dataset,
        description=description,
        attribution=attribution,
        tables=[
            TableView(name=t, rows=info["rows"], columns=len(info["columns"]))
            for t, info in sorted(tables.items())
        ],
        queries=queries,
    )


def export(
    records: Sequence[dict[str, Any]], split: str, seed: int, eval_dir: Path = report.EVAL_DIR
) -> tuple[list[DatabaseView], list[QuerySet]]:
    """Databases and their featured queries, scored exactly as the evaluation scored them."""
    schemas = sorted({r["schema"] for r in records})
    tables = ranker.load_tables(schemas, data.LABELS_DIR)
    pick = report.advisor_method(split, eval_dir, tables)
    config = advisor.Config.load(advisor.CONFIG_PATH)
    model = lgb.Booster(model_file=str(config.ranker_path))
    served = json.loads(advisor.CONFIG_PATH.read_text())["generator"]["predictions"]
    llm = {
        r["query_id"]: [IndexCandidate.model_validate(c) for c in r["candidates"]]
        for r in read_records(report.generator_path(split, served, eval_dir))
    }
    llm_entries = {
        r["query_id"]: r["entries"]
        for r in read_records(report.estimates_path(split, served, eval_dir))
    }
    extra = report.extra_by_query(report.extra_path(split, eval_dir))

    databases, sets = [], []
    for schema in schemas:
        rows = [r for r in records if r["schema"] == schema]
        picks = {r["query_id"]: pick(r) for r in rows}
        verdicts = {
            r["query_id"]: verdict(
                score(
                    r["query_id"],
                    schema,
                    picks[r["query_id"]],
                    outcomes(r, extra.get(r["query_id"], [])),
                )
            )
            for r in rows
        }
        chosen = featured(verdicts, seed, schema)
        by_id = {r["query_id"]: r for r in rows}
        views = [
            query_view(
                by_id[q],
                picks[q],
                llm.get(q, []),
                llm_entries.get(q, []),
                extra.get(q, []),
                model,
                config.threshold,
                tables,
            )
            for q in chosen
        ]
        databases.append(database_view(schema, tables[schema], chosen))
        sets.append(QuerySet(database_id=schema, queries=views))
    return databases, sets
