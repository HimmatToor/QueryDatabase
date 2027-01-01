"""Workload simulator data: greedy's predicted choice over a grid, plus measured replays.

The grid is what the sliders move over. Its numbers are calibrated HypoPG predictions
(the optimizer's own objective) and the site labels them so. The measured points are
the replayed instances from results/phase6/<split>_workloads.json.
"""

from collections.abc import Mapping
from typing import Any

import numpy as np
import psycopg

from querydatabase.candidates.ddl import create_index
from querydatabase.contracts import IndexCandidate
from querydatabase.export.models import (
    GridPoint,
    ReplayPoint,
    WorkloadIndex,
    WorkloadItemView,
    WorkloadView,
)
from querydatabase.optimizer import run, solve

READ_SHARES = [round(0.1 * k, 1) for k in range(1, 10)]
BUDGET_STEPS = 9  # tenths of the largest unlimited greedy set, then unlimited


def _items(state: Mapping[str, Any], kind: str) -> list[WorkloadItemView]:
    base = state["baseline"]["timings"]
    return [
        WorkloadItemView(
            id=i["id"],
            kind=i["kind"],
            sql=i["sql"],
            table=i["id"].split(".")[1] if kind == "writes" else None,
            baseline_ms=float(np.median(base[i["id"]])),
        )
        for i in state[kind]
    ]


def grid(
    conn: psycopg.Connection, state: Mapping[str, Any], exponent: float
) -> tuple[list[int | None], list[GridPoint]]:
    costs = run.read_costs(conn, state, exponent)
    problems = {share: run.problem(state, costs, share) for share in READ_SHARES}
    largest = max(sum(p.bytes[i] for i in solve.greedy(p, None)) for p in problems.values())
    budgets: list[int | None] = [
        int(largest * k / (BUDGET_STEPS + 1)) for k in range(1, BUDGET_STEPS + 1)
    ]
    budgets.append(None)
    points = []
    for share, p in problems.items():
        for budget in budgets:
            chosen = solve.greedy(p, budget)
            points.append(
                GridPoint(
                    read_share=share,
                    budget_bytes=budget,
                    set=sorted(chosen),
                    bytes=sum(p.bytes[i] for i in chosen),
                    predicted_net_ms=solve.objective(p, chosen),
                    predicted_read_saved_ms=solve.read_saving(p, chosen),
                    predicted_write_added_ms=sum(p.write_ms[i] for i in chosen),
                )
            )
    return budgets, points


def replayed(state: Mapping[str, Any], summary: Mapping[str, Any]) -> list[ReplayPoint]:
    budget_bytes = {(s["mix"], s["budget"]): s["budget_bytes"] for s in state["solutions"]}
    points = []
    for inst in summary["instances"]:
        if inst["schema"] != state["schema"]:
            continue
        for method, found in inst["methods"].items():
            points.append(
                ReplayPoint(
                    mix=inst["mix"],
                    read_share=run.MIXES[inst["mix"]],
                    budget=inst["budget"],
                    budget_bytes=budget_bytes[inst["mix"], inst["budget"]],
                    method=method,
                    set=found["set"],
                    predicted_net_ms=found["predicted_net_ms"],
                    measured_net_ms=found["measured"]["net_ms"],
                    measured_ci95=tuple(found["measured"]["ci95"]),
                )
            )
    return points


def export(
    conn: psycopg.Connection,
    state: Mapping[str, Any],
    summary: Mapping[str, Any],
    exponent: float,
) -> WorkloadView:
    budgets, points = grid(conn, state, exponent)
    candidates = [IndexCandidate.model_validate(c) for c in state["candidates"]]
    return WorkloadView(
        database_id=state["schema"],
        split=state["split"],
        reads=_items(state, "reads"),
        writes=_items(state, "writes"),
        indexes=[
            WorkloadIndex(index=c, ddl=create_index(c).as_string(), bytes=b)
            for c, b in zip(candidates, state["index_bytes"], strict=True)
        ],
        read_shares=READ_SHARES,
        budgets=budgets,
        grid=points,
        measured=replayed(state, summary),
    )
