"""Summaries of labelled data: the pilot report and dataset statistics.

Refuses test-split records, so test outcomes stay unseen until phase 6.
"""

import statistics
from collections import Counter, defaultdict
from typing import Any

from querydatabase.datagen.label import FAST_MS


def _quantiles(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    values = sorted(values)

    def at(q: float) -> float:
        return values[min(len(values) - 1, int(q * len(values)))]

    return {
        "min": values[0],
        "p25": at(0.25),
        "median": statistics.median(values),
        "p75": at(0.75),
        "p90": at(0.9),
        "max": values[-1],
        "mean": statistics.fmean(values),
    }


def _same_index(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    if a is None or b is None:
        return False
    return (a["table"], a["columns"], sorted(a["include"])) == (
        b["table"],
        b["columns"],
        sorted(b["include"]),
    )


def summarize(records: list[dict[str, Any]], planned_queries: int = 4000) -> dict[str, Any]:
    if any(r.get("split") == "test" for r in records):
        raise ValueError("refusing to summarise test-split records before phase 6")
    labelled = [r for r in records if r["status"] == "labelled"]
    slow_enough = [r for r in labelled if not r.get("fast")]
    helps = [r for r in labelled if r["label"]["index"] is not None]
    seconds = [r["seconds"] for r in records if "seconds" in r]

    hypopg_top_is_best = 0
    best_measured_by_rank: Counter[int] = Counter()
    for r in helps:
        ranked = sorted(
            (c for c in r["candidates"] if c["used_in_hypothetical_plan"]),
            key=lambda c: c["estimated_cost_ratio"],
        )
        best = r["label"]["index"]
        if ranked and _same_index(ranked[0]["candidate"], best):
            hypopg_top_is_best += 1
        for rank, c in enumerate(ranked):
            if _same_index(c["candidate"], best):
                best_measured_by_rank[rank + 1] += 1
                break
        else:
            best_measured_by_rank[0] += 1  # 0 = HypoPG did not rate it at all

    by_shape: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in labelled:
        by_shape[r["shape"]].append(r)

    measurement_status = Counter(m["status"] for r in labelled for m in r["measurements"])
    origins = Counter(
        c["origin"]
        for r in helps
        for c in r["candidates"]
        if _same_index(c["candidate"], r["label"]["index"])
    )
    mean_seconds = statistics.fmean(seconds) if seconds else 0.0
    return {
        "records": len(records),
        "schemas": dict(Counter(r["schema"] for r in records)),
        "status": dict(Counter(r["status"] for r in records)),
        "labelled": len(labelled),
        "fast_share_of_labelled": sum(bool(r.get("fast")) for r in labelled) / len(labelled)
        if labelled
        else None,
        "index_helps_share": len(helps) / len(labelled) if labelled else None,
        "no_index_helps_share_at_least_5ms": (
            sum(r["label"]["index"] is None for r in slow_enough) / len(slow_enough)
            if slow_enough
            else None
        ),
        "fast_threshold_ms": FAST_MS,
        "seconds_per_record": _quantiles(seconds),
        "total_hours": sum(seconds) / 3600,
        "projected_hours_for_planned": mean_seconds * planned_queries / 3600,
        "planned_queries": planned_queries,
        "probe_ms": _quantiles([r["probe_ms"] for r in records if r.get("probe_ms") is not None]),
        "best_speedup": _quantiles([r["label"]["speedup"] for r in helps]),
        "helpful_candidates_per_improvable_query": _quantiles(
            [float(r["label"]["helpful_count"]) for r in helps]
        ),
        "best_index_origin": dict(origins),
        "hypopg_top_is_measured_best": hypopg_top_is_best / len(helps) if helps else None,
        "measured_best_hypopg_rank": {str(k): v for k, v in sorted(best_measured_by_rank.items())},
        "measurement_status": dict(measurement_status),
        "by_shape": {
            shape: {
                "labelled": len(rs),
                "index_helps_share": sum(r["label"]["index"] is not None for r in rs) / len(rs),
            }
            for shape, rs in sorted(by_shape.items())
        },
    }


def counts(records: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Record status per split and schema. No outcomes, so it is safe for the test split."""
    out: dict[str, dict[str, int]] = defaultdict(Counter)
    for r in records:
        out[f"{r['split']}/{r['schema']}"][r["status"]] += 1
    return {key: dict(c) for key, c in sorted(out.items())}


def samples(records: list[dict[str, Any]], count: int = 12) -> list[dict[str, Any]]:
    """A spread of labelled examples for human review: helped and not, several shapes."""
    labelled = [r for r in records if r["status"] == "labelled" and r.get("split") != "test"]
    helped = [r for r in labelled if r["label"]["index"]]
    not_helped = [r for r in labelled if not r["label"]["index"]]
    picked = helped[: count // 2] + not_helped[: count - count // 2]
    return [
        {
            "query_id": r["query_id"],
            "shape": r["shape"],
            "sql": r["sql"],
            "probe_ms": r["probe_ms"],
            "label": r["label"],
            "measured": [
                {
                    "candidate": m["candidate"],
                    "status": m["status"],
                    "speedup": m["speedup"],
                    "index_used": m["index_used"],
                }
                for m in r["measurements"]
            ],
        }
        for r in picked
    ]
