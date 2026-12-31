"""Measured workload passes: how every recommended set is verified (SPEC section 9).

A pass builds an index set inside a transaction that is always rolled back, then times
each read as qp_runner (2 warm-up and 7 measured runs) and each write as qp_ddl (each
run undone by a savepoint). Sets are measured B, S1, B, S2, B, ... as single indexes
are, and a set is compared with the two baseline passes around it.
"""

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import psycopg
from psycopg import sql

from querydatabase.benchmark import runner, sandbox
from querydatabase.benchmark.stats import CONFIDENCE, pass_sigma
from querydatabase.contracts import IndexCandidate
from querydatabase.optimizer import Item, writes

RESAMPLES = 2_000

Timings = Mapping[str, Sequence[float]]


def run_pass(
    conn: psycopg.Connection, items: Sequence[Item], indexes: Sequence[IndexCandidate]
) -> dict[str, Any]:
    with sandbox.index_set_pass(conn, list(indexes)) as built:
        timings: dict[str, tuple[float, ...]] = {}
        for item in items:
            if item.kind == "read":
                with sandbox.as_runner(conn):
                    timings[item.id] = runner.timed_runs(conn, item.sql)
            else:
                timings[item.id] = writes.timed(conn, item.sql)
    # A rolled-back write still leaves dead rows and extends the table file. VACUUM
    # removes them and trims the empty pages at the end, so passes do not bloat tables.
    # INDEX_CLEANUP ON: with few dead rows VACUUM may skip index cleanup, which leaves
    # the dead row slots in place and the table untrimmed.
    for table in sorted({i.id.rsplit(".", 1)[0] for i in items if i.kind == "write"}):
        schema, name = table.split(".")
        conn.execute(sql.SQL("VACUUM (INDEX_CLEANUP ON) {}").format(sql.Identifier(schema, name)))
    return {
        "timings": timings,
        "index_bytes": [b.bytes for b in built],
        "build_ms": [b.build_ms for b in built],
    }


def net_saving(
    weights: Mapping[str, float],
    kinds: Mapping[str, str],
    before: Timings,
    after: Timings,
    with_set: Timings,
    noise: tuple[float, float] | None,
    seed: int,
) -> dict[str, Any]:
    """Weighted ms saved per period: reads saved minus writes added, with a 95% interval.

    The interval resamples runs within each pass and, with a noise profile, shifts each
    pass as a whole by the fitted pass-level noise (as `stats.speedup_ci` does); the
    baseline averages two passes.
    """
    rng = np.random.default_rng(seed)
    point = {"read": 0.0, "write": 0.0}
    draws = np.zeros(RESAMPLES)
    for item, w in weights.items():
        base = np.asarray([*before[item], *after[item]])
        cand = np.asarray(with_set[item])
        point[kinds[item]] += w * (float(np.median(base)) - float(np.median(cand)))
        b = np.median(rng.choice(base, size=(RESAMPLES, base.size)), axis=1)
        c = np.median(rng.choice(cand, size=(RESAMPLES, cand.size)), axis=1)
        if noise is not None:
            sigma_b = pass_sigma(*noise, float(np.median(base))) / math.sqrt(2)
            sigma_c = pass_sigma(*noise, float(np.median(cand)))
            b *= np.exp(rng.normal(0, sigma_b, RESAMPLES))
            c *= np.exp(rng.normal(0, sigma_c, RESAMPLES))
        draws += w * (b - c)
    alpha = 1 - CONFIDENCE
    low, high = np.quantile(draws, [alpha / 2, 1 - alpha / 2])
    return {
        "net_ms": point["read"] + point["write"],
        "read_saved_ms": point["read"],
        "write_added_ms": -point["write"],
        "ci95": [float(low), float(high)],
    }
