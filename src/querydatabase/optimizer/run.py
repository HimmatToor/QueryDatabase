"""One schema's workload experiment, resumable: state is saved after every pass.

1. Setup: a seeded sample of labelled read queries; candidates are the frozen advisor's
   picks for them; generated writes on every table with a candidate.
2. Write cost: per table, passes B, C1, B, C2, ... over its writes; the time an index
   adds to a write is its pass median minus the pooled baselines around it.
3. Baseline: one pass of the whole workload; its read medians are base_ms.
4. Solve, for every read/write mix and storage budget: greedy, exact (CP-SAT), and two
   baselines (each query's first advisor pick; greedy that ignores writes).
5. Replay: every distinct chosen set is measured against the baselines around it.

Holds the sandbox benchmark lock and refuses to continue if the environment changed.
"""

import json
import random
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import psycopg

from querydatabase.benchmark import sandbox
from querydatabase.catalog import load_catalog
from querydatabase.contracts import IndexCandidate
from querydatabase.eval import data, ranker, report
from querydatabase.optimizer import Item, costs, replay, solve, writes

STATE_DIR = Path("data/optimizer")
READS = 20
MAX_READ_MS = 2_000.0  # keeps a replay pass to minutes; labelled queries go up to 10 s
MIXES = {"read_heavy": 0.9, "balanced": 0.5, "write_heavy": 0.1}  # read share of executions
EXECUTIONS = 100.0  # statements per workload period
BUDGETS = {"5%": 0.05, "25%": 0.25, "unlimited": None}  # of the candidate tables' size
METHODS = ("greedy", "exact", "first_picks", "greedy_ignoring_writes")


class EnvironmentChanged(RuntimeError):
    """The sandbox differs from when this schema's experiment started."""


def environment_id(conn: psycopg.Connection, schema: str) -> str:
    """The sandbox fingerprint with table sizes only, for resuming an experiment.

    Write passes are rolled back and VACUUM trims the tables back, but a B-tree keeps
    pages it grew into, and ANALYZE rewrites row estimates in place (docs/decisions.md).
    So indexes count by name only and row estimates not at all; table sizes in pages,
    settings, versions and host stay in the fingerprint.
    """
    details = sandbox.environment(conn, schema)
    kinds: dict[str, str] = dict(
        conn.execute(
            "SELECT c.relname, c.relkind FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s",
            (schema,),
        ).fetchall()
    )
    details["dataset"]["relations"] = [
        [name, pages] if kinds.get(name) == "r" else [name]
        for name, _, pages in details["dataset"]["relations"]
    ]
    return sandbox.environment_id(details)


def table_bytes(conn: psycopg.Connection, schema: str, table: str) -> int:
    row = conn.execute("SELECT pg_table_size(%s::regclass)", (f"{schema}.{table}",)).fetchone()
    return int(row[0]) if row else 0


def state_path(split: str, schema: str) -> Path:
    return STATE_DIR / split / f"{schema}.json"


def load_state(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text()) if path.exists() else {}


def _save(path: Path, state: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state) + "\n")
    tmp.replace(path)


def sample_reads(records: Sequence[dict[str, Any]], seed: int) -> list[dict[str, Any]]:
    pool = [
        r
        for r in records
        if r["status"] == "labelled" and r["probe_ms"] is not None and r["probe_ms"] <= MAX_READ_MS
    ]
    pool.sort(key=lambda r: r["query_id"])
    return random.Random(f"workload:{seed}").sample(pool, min(READS, len(pool)))


def weights(reads: Sequence[str], writes_: Sequence[str], read_share: float) -> dict[str, float]:
    if not writes_:
        read_share = 1.0
    return {q: EXECUTIONS * read_share / len(reads) for q in reads} | {
        w: EXECUTIONS * (1 - read_share) / len(writes_) for w in writes_
    }


def write_overheads(state: Mapping[str, Any]) -> dict[tuple[str, int], float]:
    """Median ms each candidate adds to each write on its table (can be negative: noise)."""
    out = {}
    for passes in state["write_passes"].values():
        for k in range(1, len(passes), 2):
            before, cand, after = passes[k - 1], passes[k], passes[k + 1]
            for item, timings in cand["timings"].items():
                base = [*before["timings"][item], *after["timings"][item]]
                out[item, cand["candidate"]] = float(np.median(timings) - np.median(base))
    return out


def problem(
    state: Mapping[str, Any], set_costs: costs.SetCosts, read_share: float
) -> solve.Problem:
    reads = [r["id"] for r in state["reads"]]
    write_ids = [w["id"] for w in state["writes"]]
    w = weights(reads, write_ids, read_share)
    overhead = write_overheads(state)
    write_ms = [0.0] * len(state["candidates"])
    for (item, i), ms in overhead.items():
        write_ms[i] += w[item] * max(0.0, ms)  # a write cannot get faster from an index
    return solve.Problem(
        queries=reads,
        weights=w,
        base_ms=set_costs.base_ms,
        bytes=state["index_bytes"],
        write_ms=write_ms,
        read_ms=set_costs.read_ms,
    )


def run(
    ddl_dsn: str,
    runner_dsn: str,
    split: str,
    schema: str,
    exponent: float,
    seed: int,
    labels_dir: Path = data.LABELS_DIR,
    eval_dir: Path = report.EVAL_DIR,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    path = state_path(split, schema)
    state = load_state(path)
    records = [r for r in data.load(split, labels_dir) if r["schema"] == schema]
    with psycopg.connect(ddl_dsn, autocommit=True) as conn, sandbox.benchmark_lock(conn):
        env_id = environment_id(conn, schema)
        if "environment_id" not in state:
            state |= _setup(conn, records, split, schema, seed, labels_dir, eval_dir)
            state["environment_id"] = env_id
            _save(path, state)
        elif state["environment_id"] != env_id:
            raise EnvironmentChanged(f"{schema}: sandbox changed since this experiment began")
        log(
            f"{schema}: {len(state['reads'])} reads, {len(state['writes'])} writes, "
            f"{len(state['candidates'])} candidates"
        )
        candidates = [IndexCandidate.model_validate(c) for c in state["candidates"]]
        items = [Item(**i) for i in [*state["reads"], *state["writes"]]]

        for done in _write_passes(conn, state, candidates, items):
            _save(path, state)
            log(f"{schema}: write cost {done}")
        if "baseline" not in state:
            state["baseline"] = replay.run_pass(conn, items, [])
            _save(path, state)
            log(f"{schema}: baseline pass")

        if "solutions" not in state:
            with psycopg.connect(runner_dsn, autocommit=True) as runner_conn:
                state["solutions"] = _solve(runner_conn, state, exponent, seed)
            _save(path, state)
            log(f"{schema}: solved {len(state['solutions'])} instances")

        for done in _replay(conn, state, candidates, items):
            _save(path, state)
            log(f"{schema}: replay {done}")
    return state


def _setup(
    conn: psycopg.Connection,
    records: Sequence[dict[str, Any]],
    split: str,
    schema: str,
    seed: int,
    labels_dir: Path,
    eval_dir: Path,
) -> dict[str, Any]:
    reads = sample_reads(records, seed)
    tables = ranker.load_tables({schema}, labels_dir)
    advise = report.advisor_method(split, eval_dir, tables)
    candidates: dict[Any, IndexCandidate] = {}
    first: dict[str, Any] = {}
    for r in reads:
        picks = advise(r)
        for c in picks:
            candidates.setdefault(c.key, c)
        if picks:
            first[r["query_id"]] = picks[0].key
    ordered = list(candidates.values())
    position = {c.key: i for i, c in enumerate(ordered)}
    catalog = load_catalog(conn, schema)
    by_table = {c.table for c in ordered}
    write_items = writes.items(conn, schema, sorted(by_table), catalog, seed)
    return {
        "split": split,
        "schema": schema,
        "seed": seed,
        "reads": [
            {"id": r["query_id"], "kind": "read", "sql": r["sql"], "weight": 1.0} for r in reads
        ],
        "read_tables": {
            r["query_id"]: [t["table"] for t in r["features"]["tables"]] for r in reads
        },
        "writes": [vars(w) for w in write_items],
        "candidates": [c.model_dump(mode="json") for c in ordered],
        "first_picks": {q: position[k] for q, k in first.items()},
        "table_bytes": {t: table_bytes(conn, schema, t) for t in sorted(by_table)},
        "write_passes": {},
    }


def _write_passes(
    conn: psycopg.Connection,
    state: dict[str, Any],
    candidates: Sequence[IndexCandidate],
    items: Sequence[Item],
) -> Iterator[str]:
    """Per table: B, C1, B, C2, ..., B over that table's writes. Resumes mid-table."""
    by_table: dict[str, list[int]] = {}
    for i, c in enumerate(candidates):
        by_table.setdefault(c.table, []).append(i)
    state.setdefault("index_bytes", [0] * len(candidates))
    for table, indexes in sorted(by_table.items()):
        table_writes = [i for i in items if i.kind == "write" and i.id.split(".")[1] == table]
        passes = state["write_passes"].setdefault(table, [])  # no writes: sizes only
        while len(passes) < 2 * len(indexes) + 1:
            k = len(passes)
            if k % 2 == 0:
                passes.append(replay.run_pass(conn, table_writes, []) | {"candidate": None})
            else:
                i = indexes[k // 2]
                result = replay.run_pass(conn, table_writes, [candidates[i]])
                state["index_bytes"][i] = result["index_bytes"][0]
                passes.append(result | {"candidate": i})
            yield f"{table} {len(passes)}/{2 * len(indexes) + 1}"


def _solve(
    conn: psycopg.Connection, state: Mapping[str, Any], exponent: float, seed: int
) -> list[dict[str, Any]]:
    candidates = [IndexCandidate.model_validate(c) for c in state["candidates"]]
    base_ms = {
        r["id"]: float(np.median(state["baseline"]["timings"][r["id"]])) for r in state["reads"]
    }
    set_costs = costs.SetCosts(
        conn,
        {r["id"]: r["sql"] for r in state["reads"]},
        {q: set(t) for q, t in state["read_tables"].items()},
        candidates,
        base_ms,
        exponent,
    )
    total_bytes = sum(state["table_bytes"].values())
    out = []
    for mix, share in MIXES.items():
        p = problem(state, set_costs, share)
        for label, fraction in BUDGETS.items():
            budget = None if fraction is None else int(fraction * total_bytes)
            found = solve.exact(p, budget, seed)
            sets = {
                "greedy": solve.greedy(p, budget),
                "exact": found.chosen,
                "first_picks": solve.first_picks(p, state["first_picks"], budget),
                "greedy_ignoring_writes": solve.greedy(p.without_writes(), budget),
            }
            out.append(
                {
                    "mix": mix,
                    "budget": label,
                    "budget_bytes": budget,
                    "exact_optimal": found.optimal,
                    "methods": {
                        name: {
                            "set": sorted(s),
                            "predicted_net_ms": solve.objective(p, s),
                            "predicted_read_saved_ms": solve.read_saving(p, s),
                            "facility_value_ms": solve.facility_value(p, s),
                            "bytes": sum(p.bytes[i] for i in s),
                        }
                        for name, s in sets.items()
                    },
                }
            )
    return out


def distinct_sets(state: Mapping[str, Any]) -> list[list[int]]:
    seen: list[list[int]] = []
    for instance in state["solutions"]:
        for found in instance["methods"].values():
            if found["set"] and found["set"] not in seen:
                seen.append(found["set"])
    return seen


def _replay(
    conn: psycopg.Connection,
    state: dict[str, Any],
    candidates: Sequence[IndexCandidate],
    items: Sequence[Item],
) -> Iterator[str]:
    """Baseline, then each set followed by a baseline: B S1 B S2 B ... (B0 is shared)."""
    sets = distinct_sets(state)
    passes = state.setdefault("replay", [])
    if not passes:
        passes.append(state["baseline"] | {"set": None})
    while len(passes) < 2 * len(sets) + 1:
        k = len(passes)
        chosen = sets[k // 2] if k % 2 == 1 else None
        indexes = [candidates[i] for i in chosen] if chosen else []
        passes.append(replay.run_pass(conn, items, indexes) | {"set": chosen})
        yield f"{len(passes)}/{2 * len(sets) + 1}"


SKIPPED_SCHEMAS = {"job"}  # per-query evaluation only: a JOB replay takes hours per set


def complete(state: Mapping[str, Any]) -> bool:
    if "solutions" not in state:
        return False
    return len(state.get("replay", [])) == 2 * len(distinct_sets(state)) + 1


def measured(
    state: Mapping[str, Any],
    chosen: list[int],
    mix: str,
    noise: tuple[float, float] | None,
    seed: int,
) -> dict[str, Any]:
    if not chosen:
        return {"net_ms": 0.0, "read_saved_ms": 0.0, "write_added_ms": 0.0, "ci95": [0.0, 0.0]}
    j = distinct_sets(state).index(chosen)
    passes = state["replay"]
    items = [*state["reads"], *state["writes"]]
    w = weights([i["id"] for i in state["reads"]], [i["id"] for i in state["writes"]], MIXES[mix])
    return replay.net_saving(
        w,
        {i["id"]: i["kind"] for i in items},
        passes[2 * j]["timings"],
        passes[2 * j + 2]["timings"],
        passes[2 * j + 1]["timings"],
        noise,
        seed + j,
    )


def summarize(
    states: Sequence[Mapping[str, Any]], noise: tuple[float, float] | None, seed: int
) -> dict[str, Any]:
    """Predicted and measured net saving for every schema, mix, budget and method."""
    instances = []
    for state in states:
        if not complete(state):
            continue
        for instance in state["solutions"]:
            row = {
                "schema": state["schema"],
                "mix": instance["mix"],
                "budget": instance["budget"],
                "exact_optimal": instance["exact_optimal"],
                "methods": {},
            }
            for name, found in instance["methods"].items():
                row["methods"][name] = found | {
                    "measured": measured(state, found["set"], instance["mix"], noise, seed)
                }
            instances.append(row)

    def per_method(name: str) -> dict[str, Any]:
        found = [i["methods"][name] for i in instances]
        return {
            "instances": len(found),
            "measured_net_ms_total": sum(f["measured"]["net_ms"] for f in found),
            "verified_gain": sum(f["measured"]["ci95"][0] > 0 for f in found),
            "verified_loss": sum(f["measured"]["ci95"][1] < 0 for f in found),
            "empty_set": sum(not f["set"] for f in found),
        }

    gaps = [
        {
            "schema": i["schema"],
            "mix": i["mix"],
            "budget": i["budget"],
            "same_set": i["methods"]["greedy"]["set"] == i["methods"]["exact"]["set"],
            "set_objective_greedy_minus_exact": i["methods"]["greedy"]["predicted_net_ms"]
            - i["methods"]["exact"]["predicted_net_ms"],
            "facility_exact_minus_greedy": i["methods"]["exact"]["facility_value_ms"]
            - i["methods"]["greedy"]["facility_value_ms"],
            "measured_greedy_minus_exact": i["methods"]["greedy"]["measured"]["net_ms"]
            - i["methods"]["exact"]["measured"]["net_ms"],
        }
        for i in instances
    ]
    pairs = [
        (f["predicted_net_ms"], f["measured"]["net_ms"])
        for i in instances
        for f in i["methods"].values()
        if f["set"]
    ]
    return {
        "schemas": sorted({s["schema"] for s in states if complete(s)}),
        "incomplete": sorted(s["schema"] for s in states if not complete(s)),
        "settings": {
            "reads": READS,
            "max_read_ms": MAX_READ_MS,
            "mixes": MIXES,
            "executions_per_period": EXECUTIONS,
            "budgets": BUDGETS,
            "seed": seed,
            "noise_profile": noise is not None,
        },
        "methods": {name: per_method(name) for name in METHODS},
        "greedy_vs_exact": {
            "instances": len(gaps),
            "same_set": sum(g["same_set"] for g in gaps),
            "exact_all_optimal": all(i["exact_optimal"] for i in instances),
            "rows": gaps,
        },
        "prediction": {
            "sets": len(pairs),
            "median_measured_over_predicted": float(np.median([m / p for p, m in pairs if p]))
            if pairs
            else None,
        },
        "instances": instances,
    }
