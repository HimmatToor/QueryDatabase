"""The single-query advisor: what `recommend` runs and phase 6 evaluates.

Candidates come from rules, seeded random variations (the labelling pool, so the ranker
sees the pool it was evaluated on) and the generator. Every candidate gets a HypoPG
estimate, the ranker scores them, and the ranker and generator must agree before
anything is recommended (docs/decisions.md). Nothing is built here: picks are
unmeasured until the benchmark measures them.
"""

import hashlib
import json
import random
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import lightgbm as lgb
import psycopg

from querydatabase.analyzer.analyze import explain_with_fallback
from querydatabase.analyzer.plan import parse_plan
from querydatabase.analyzer.sql import extract_features
from querydatabase.benchmark import sandbox
from querydatabase.candidates.rules import rule_candidates
from querydatabase.candidates.validator import Estimate, columns_exist, dedupe, estimate
from querydatabase.catalog import load_catalog, load_table_info
from querydatabase.contracts import IndexCandidate
from querydatabase.datagen import label
from querydatabase.eval import ranker
from querydatabase.eval.baselines import too_fast
from querydatabase.generator import output, prompt
from querydatabase.generator.infer import Generator, peak_rss_mb

CONFIG_PATH = Path("config/advisor.json")


@dataclass(frozen=True)
class Config:
    generator_path: Path
    generator_sha256: str
    ranker_path: Path
    ranker_sha256: str
    threshold: float
    strict: bool
    seed: int

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "Config":
        raw = json.loads(path.read_text())
        return cls(
            generator_path=Path(raw["generator"]["path"]),
            generator_sha256=raw["generator"]["sha256"],
            ranker_path=Path(raw["ranker"]["path"]),
            ranker_sha256=raw["ranker"]["sha256"],
            threshold=float(raw["ranker"]["threshold"]),
            strict=raw["combination"] == "gated_strict",
            seed=int(raw["seed"]),
        )


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class Advice:
    picks: list[IndexCandidate]  # at most 3, best first; empty means "add no index"
    estimates: list[Estimate]  # every valid candidate's HypoPG estimate (not measured)
    generator_valid: bool
    probe_ms: float | None  # one timed run; None if it hit the 10 s probe limit
    seconds: dict[str, float]  # wall time per stage
    peak_rss_mb: float


def sql_seed(seed: int, sql: str) -> int:
    return seed + zlib.crc32(sql.encode())


class Advisor:
    def __init__(self, config: Config, threads: int | None = None) -> None:
        for path, expected in [
            (config.generator_path, config.generator_sha256),
            (config.ranker_path, config.ranker_sha256),
        ]:
            if sha256(path) != expected:
                raise ValueError(f"{path} does not match the sha256 in the advisor config")
        self.config = config
        self.model = lgb.Booster(model_file=str(config.ranker_path))
        self.generator = Generator(config.generator_path, config.seed, threads)

    def advise(self, conn: psycopg.Connection, sql: str, schema: str) -> Advice:
        seconds: dict[str, float] = {}
        clock = time.perf_counter()

        def lap(stage: str) -> None:
            nonlocal clock
            now = time.perf_counter()
            seconds[stage] = now - clock
            clock = now

        conn.execute("SELECT set_config('search_path', %s, false)", (schema,))
        probe_ms = label.probe(conn, sql)
        lap("probe")
        catalog = load_catalog(conn, schema)
        features = extract_features(sql, catalog, schema)
        with sandbox.baseline_pass(conn):
            explain, _ = explain_with_fallback(conn, sql)
        stats = label.table_stats(conn, schema)
        lap("analyze")

        reply = self.generator.generate(prompt.messages(sql, features, stats, parse_plan(explain)))
        parsed = output.parse(reply["text"], schema, stats)
        lap("generate")

        tables = {t.table: load_table_info(conn, schema, t.table) for t in features.tables}
        rules = rule_candidates(features, tables)
        rng = random.Random(sql_seed(self.config.seed, sql))
        variations = label.random_variations(features, rng)
        origin: dict[Any, str] = {}
        for name, found in [("llm", parsed.candidates), ("random", variations), ("rule", rules)]:
            origin |= {c.key: name for c in found}  # rule wins, as in labelling
        pool = [
            c
            for c in dedupe([*rules, *variations, *parsed.candidates])
            if columns_exist(c, catalog)
        ]
        estimates = estimate(conn, sql, pool)
        lap("estimate")

        record = {
            "query_id": "advice",
            "schema": schema,
            "probe_ms": label.PROBE_TIMEOUT_MS if probe_ms is None else probe_ms,
            "features": features.model_dump(mode="json"),
            "plan": explain,
            "measurements": [],
            "candidates": [
                {
                    "candidate": e.candidate.model_dump(mode="json"),
                    "origin": origin[e.candidate.key],
                    "estimated_cost_ratio": e.cost_ratio,
                    "used_in_hypothetical_plan": e.used,
                }
                for e in estimates
            ],
        }
        scored = ranker.score_candidates(self.model, record, {schema: stats}, False)
        proposed = [] if too_fast(record) else parsed.candidates
        picks = ranker.agree(proposed, scored.picks(self.config.threshold), self.config.strict)
        lap("rank")

        return Advice(
            picks=picks,
            estimates=sorted(estimates, key=lambda e: e.cost_ratio),
            generator_valid=parsed.valid,
            probe_ms=probe_ms,
            seconds=seconds | {"total": sum(seconds.values())},
            peak_rss_mb=peak_rss_mb(),
        )
