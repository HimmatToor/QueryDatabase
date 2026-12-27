# QueryPilot: Project Specification

Status: approved plan, no code written yet. This file is the source of truth for scope and design. `CLAUDE.md` holds the working rules.

## 1. Summary

QueryPilot recommends PostgreSQL indexes and proves whether they help. Given a query (or a weighted workload), it:

1. parses the SQL and the execution plan,
2. generates index candidates with rules and a fine-tuned LLM,
3. ranks them with a small learned model,
4. builds the best ones in a sandbox and measures them,
5. picks the index set that best balances read gain, write cost and storage.

**Core principle: models propose, Postgres decides.** No speedup is ever shown to a user unless it was measured. Estimates are labelled as estimates.

**Headline feature:** the workload optimizer (step 5). Single-query index advice already exists elsewhere; the measured read/write/storage tradeoff is the differentiator.

### Goals
- A portfolio project a recruiter can understand in two minutes and an engineer can question for an hour.
- An honest evaluation against strong baselines, published even where QueryPilot loses.
- $0 running cost.

### Non-goals for v1
- Rewriting SQL (stretch, section 13)
- Databases other than PostgreSQL
- Connecting to visitors' databases, or running visitors' SQL on the public server
- User accounts, billing, multi-tenancy
- Reinforcement learning with live database rewards

## 2. Constraints

| Constraint | Value |
|---|---|
| Developer machine | Intel Mac (x86_64), 16 GB RAM, no NVIDIA GPU. Docker runs in a Linux VM |
| Developer experience | Has used React/TypeScript, FastAPI, PostgreSQL/Docker and PyTorch/Hugging Face |
| Time | 3 months or more |
| Budget | $0. Ask before using anything that needs payment |
| Training | Kaggle notebooks: 2x T4 (16 GB each), about 30 GPU hours a week, 12-hour sessions |
| Serving | CPU only |

Consequences:
- Local Postgres gets about 4 GB of RAM. Keep each benchmark database under about 5 GB on disk.
- T4 GPUs do not support bf16 natively. Train in fp16.
- Training must checkpoint and resume across sessions.

## 3. Decisions already made

| Area | Decision | Reason |
|---|---|---|
| Model role | LLM generates candidates, separate model ranks them | User's choice |
| Generator | Start with Qwen2.5-Coder-1.5B-Instruct. Compare with Qwen3.5-2B before the main training run | Both Apache 2.0 and small enough for CPU |
| Ranker | LightGBM LambdaMART on structured features | Trains in minutes on CPU, explainable, near-zero latency |
| Generator output | Constrained JSON, never raw SQL | Our code renders the DDL, so the model cannot inject SQL |
| v1 scope | B-tree indexes: single-column, composite, `INCLUDE` | Indexes cannot change query results, so verification is simple |
| Backend | One Python codebase, one API process, one worker process | No microservices |
| Job queue | Postgres table with `FOR UPDATE SKIP LOCKED` | Avoids Redis and Celery |
| Public demo | Static-first with precomputed results, live inference optional | Works even if every free backend disappears |
| Database | PostgreSQL 18 with HypoPG 1.4.x from PGDG packages | HypoPG and Dexter both support it; 19 is too new to trust for baselines |
| Generator target | Best single helpful index per query, or an empty list | Labelling measures single indexes; index sets belong to the optimizer |

Check the exact licence and model ID on the model card before downloading either model.

## 4. Architecture

```text
React + TypeScript (static site)
  | reads precomputed JSON always
  | calls API only when it is reachable
  v
FastAPI ---- app database (jobs, runs, results)
  |
  v
Worker
  1 analyzer      SQL -> AST features; EXPLAIN JSON -> plan features
  2 detectors     rule-based findings
  3 candidates    rules + LLM generator (llama.cpp, GGUF)
  4 validator     schema check, dedupe, HypoPG filter
  5 ranker        LightGBM
  6 benchmark     build top-k in sandbox, measure
  7 optimizer     choose index set for the workload
  |
  v
Sandbox Postgres (separate instance: hypopg, pg_stat_statements)
```

### Repository layout

```text
QueryDatabase/          # repo root; the Python package is querypilot
  CLAUDE.md
  SPEC.md
  README.md
  docker-compose.yml
  pyproject.toml
  src/querypilot/
    analyzer/      sql.py, plan.py, detectors.py
    candidates/    rules.py, generator.py, validator.py
    ranker/        features.py, model.py
    benchmark/     sandbox.py, runner.py, stats.py
    optimizer/     costs.py, select.py
    datagen/       schemas.py, queries.py, label.py, export.py
    evaluation/    baselines.py, metrics.py, report.py
    api/           main.py, routes/, schemas.py
    worker/        main.py
    cli.py
  training/        Kaggle notebooks and scripts
  web/             Vite + React + TypeScript
  data/            gitignored; manifests are committed
  results/         committed evaluation outputs
  tests/           unit/, integration/
```

### Stack
- Python 3.12, uv, FastAPI, Pydantic v2, psycopg 3, sqlglot, LightGBM, OR-Tools, pytest, ruff, mypy
- PostgreSQL (one pinned major version) with HypoPG, in Docker
- Transformers, PEFT, TRL, bitsandbytes on Kaggle; llama.cpp for CPU inference
- React, TypeScript, Vite, React Flow for plan trees, a lightweight chart library

Pin versions when each is first added, after checking current documentation.

## 5. Core data contracts

Define these as Pydantic models first. Every module communicates through them.

```python
class IndexCandidate(BaseModel):          # frozen, hashable for dedupe
    schema_name: str = "public"
    table: str
    columns: list[str]          # ordered key columns, 1 to 4, no duplicates
    include: list[str] = []     # disjoint from columns, no duplicates
    source: Literal["rule", "llm", "both"]
    # Identifiers must match ^[a-z_][a-z0-9_]{0,62}$. B-tree, ascending only in v1.

class PlanFinding(BaseModel):
    kind: Literal["seq_scan", "row_misestimate", "disk_sort",
                  "nested_loop_blowup", "filter_after_scan"]
    node_id: str                # path in the plan tree, e.g. "0.1.0"; EXPLAIN has no ids
    severity: float             # 0..1, node's exclusive share of execution time
    evidence: dict

class Measurement(BaseModel):
    query_id: str
    candidate: IndexCandidate
    status: Literal["ok", "baseline_timeout", "candidate_timeout",
                    "unstable", "build_failed", "error"]
    baseline_ms: list[float]    # both baseline passes, pooled
    candidate_ms: list[float]
    speedup: float | None       # median baseline / median candidate; None unless status == "ok"
    ci_low: float | None
    ci_high: float | None
    index_used: bool
    index_bytes: int
    build_ms: float
    attempts: int               # retries caused by baseline drift
    environment_id: str         # hash of PG version, config, dataset, host

class WorkloadItem(BaseModel):
    query_id: str | None = None # public mode: required, sql must be None
    sql: str | None = None      # local mode only
    kind: Literal["read", "write"]
    weight: float               # > 0
```

Exactly one of `query_id` and `sql` is set on a `WorkloadItem`.

Generator output, enforced with a JSON schema or grammar at inference:

```json
{"indexes": [{"table": "orders", "columns": ["customer_id", "order_date"], "include": []}]}
```

An empty list is a valid answer and must appear in training data. Knowing when not to add an index is part of the task.

Generator input: compact DDL for the referenced tables, row counts and column statistics (distinct count, null fraction, correlation), existing indexes, the SQL, and a condensed plan. Target under 2,000 tokens.

## 6. Benchmark protocol

The project's credibility rests on this section.

- Fixed config: JIT off, parallel workers off for v1, autovacuum off during measurement, fixed `shared_buffers`, `work_mem` and `io_method` (PG 18 async I/O changes scan timings). Record all of it in `environment_id`.
- Run `VACUUM ANALYZE` after loading data and `ANALYZE` after building an index.
- Warm cache: discard 2 warm-up runs, then take at least 7 measured runs per side. The A/A calibration check below decides whether 7 is enough.
- Building an index per run is too slow to alternate sides. Instead measure baseline, build, measure candidate, drop, then measure baseline again. Consecutive candidates for the same query share baselines (B, C1, B, C2, B, ...), which roughly halves the cost. If the baselines around a candidate differ by more than 10%, retry that candidate; after 3 attempts record it as `unstable`.
- Speedup is the median of the two pooled baseline passes over the median candidate. Report it with a bootstrap 95% confidence interval.
- An index counts as helpful only if speedup is at least 1.2x, the interval excludes 1.0, and at least 5 ms is saved.
- Only one benchmark runs at a time.
- Statement timeout is 30 s. Record timeouts as censored, not as 30 s.
- Time with the client clock around plain execution. Use `EXPLAIN ANALYZE` only for plan details, since it adds overhead.
- **A/A test:** comparing identical configurations must report "helpful" in under 5% of trials. Because of the 1.2x threshold that check is easy to pass, so also report how often the interval alone excludes 1.0. That rate should be close to 5%; well above means the intervals are too narrow and the run count must rise.

HypoPG works only with plain `EXPLAIN`, not `EXPLAIN ANALYZE`. Use it to filter candidates, never to claim a speedup.

## 7. Dataset

### Sources
- Synthetic schemas: a generator producing 20 or more varied schemas (commerce, logistics, clinic, billing and so on) with skewed and correlated columns
- TPC-H at scale factor 1
- Join Order Benchmark (IMDB)
- One small Stack Exchange site dump

Check each source's licence before use. Commit download scripts, not raw data.

Known constraints to confirm in phase 3:
- IMDB data is licensed for non-commercial use, and loaded with indexes it may exceed the 5 GB limit. Measure its size first, and leave IMDB-derived rows out of any published dataset unless the licence allows them.
- Stack Exchange dumps are CC BY-SA, so a published derivative must carry the same licence.
- TPC-H data generated with `dbgen` falls under the TPC EULA. Publish queries and labels, not generated data.

Labelling only uses queries whose baseline median is 10 s or less, so one query cannot stall a run.

### Labelling
For each query: collect candidates from rules plus random valid variations, filter with HypoPG, measure the top 8 and 2 random others, and store every measurement, including failures. The random picks stop the dataset from inheriting HypoPG's blind spots.

### Size
Pilot of 200 queries first. Use the pilot's measured time per query to set the full target; aim for 3,000 to 5,000 labelled queries. A rough estimate is about 5 minutes per query for 1 s queries without shared baselines, which would mean 300+ hours for 4,000 queries, so the pilot timing decides the target. Labelling must be resumable and able to run overnight.

### Splits
Split by **schema**, never by query.
- Train: most synthetic schemas plus TPC-H
- Validation: 3 held-out synthetic schemas
- Test: 3 other synthetic schemas, Join Order Benchmark, Stack Exchange

Do not look at test results until phase 6. Test for leakage by hashing normalised query templates across splits.

## 8. Models

### Generator
1. Baseline: untuned model with a good prompt and constrained output.
2. SFT with QLoRA. Target is the best measured helpful single index, or an empty list if nothing helped. Run a short fp16 smoke test first, because some Qwen checkpoints overflow in fp16.
3. DPO, using faster versus slower measured candidates as pairs. Keep it only if it beats SFT on validation.
4. Merge, convert to GGUF, quantize to Q4_K_M, and re-evaluate. Report any quality lost to quantization.

Suggested starting point, to be tuned on validation: rank 16, alpha 32, learning rate 1e-4, 2 to 3 epochs, max length 2,560.

### Ranker
LightGBM LambdaMART, grouped by query, with relevance from bucketed measured speedup. Features: HypoPG cost ratio, selectivity, column order match, table size, estimated index size, plan node share, candidate source. No test-schema identifiers.

It must beat ranking by HypoPG cost alone. If it does not, report that and use the simpler method.

## 9. Workload optimizer

Input: weighted reads and writes, storage budget, candidate indexes.

Choose a set S of indexes that maximises:

```text
sum(read_weight * read_ms_saved(S)) - sum(write_weight * write_ms_added(S))
subject to total_bytes(S) <= budget
```

- Read savings interact, because two indexes can serve the same query. Do not sum per-index gains. Estimate the cost of each (query, set) with HypoPG and cache it.
- Calibrate HypoPG cost to milliseconds using measured data.
- Measure write overhead directly: timed insert, update and delete batches with and without each index.
- Implement greedy first, then an exact solver (OR-Tools CP-SAT) for small candidate sets. Report the gap between them.
- The exact solver assumes each read query is served by the single best index in S (a facility-location model), using cached per-(query, index) savings. Greedy uses the true per-set HypoPG costs. The workload replay checks the assumption, and any gap it shows is reported.
- Always verify the final set with a real replay of the whole workload.

UI: a read/write slider and a storage budget slider that update the recommendation.

## 10. Evaluation

| Baseline | Purpose |
|---|---|
| No new index | Floor |
| Rules only | Does ML add anything? |
| HypoPG greedy | Classical approach |
| Dexter | Existing open source tool |
| Untuned model, same prompt | Effect of fine-tuning |
| Frontier model, prompted | Optional. Ask the user first, since it may cost money |

| Metric | Definition |
|---|---|
| Hit rate at 1 and 3 | Share of improvable queries where a helpful index is in the top k |
| Regret | Speedup lost against the best candidate measured by any method |
| False positive rate | Share of unimprovable queries that got a recommendation |
| Valid output rate | JSON parses and all columns exist |
| Workload gain | Net time saved at fixed storage budgets |
| CPU latency | p50 and p95 per recommendation, with peak RAM |

Give every method the same candidate budget. Run ablations: without the LLM, without the ranker, without plan input. Report results per dataset with confidence intervals. `querypilot eval --split test` must regenerate every number and chart in the README.

## 11. Web app and API

### Pages
1. **Playground:** choose a database and a slow query, then see the plan tree, findings, ranked candidates and measured before/after timings
2. **Workload simulator:** sliders, chosen index set, tradeoff chart
3. **Results:** evaluation tables, including losses
4. **How it works:** one diagram and a short explanation

### API
```text
GET  /health
GET  /databases
GET  /databases/{id}/queries
POST /analyze          {database_id, query_id}   -> plan, findings
POST /recommend        {database_id, query_id}   -> ranked candidates
POST /benchmarks       {database_id, query_id, candidate}  -> job_id   (local mode)
GET  /jobs/{id}
POST /workloads/optimize {database_id, items, storage_budget_bytes}
```

In public mode, `items` carry `query_id` only and requests containing `sql` are rejected.

### Modes
- **Public:** preset databases and queries only, precomputed measurements, optional live inference. The benchmark endpoint is disabled.
- **Local:** full features through Docker Compose, including custom schemas and SQL.

### Security
- The public API accepts IDs, never SQL text.
- Build DDL only from validated `IndexCandidate` objects, quoting identifiers with `psycopg.sql`.
- Sandbox and app databases are separate instances. Use a read-only role for query runs and a separate role for DDL.
- Rate limits, statement timeouts, and container CPU and memory limits.

## 12. Deployment at $0

1. **Primary: static site** on GitHub Pages or similar, with precomputed JSON. This must be a complete demo by itself.
2. **Optional live API:** Oracle Cloud Always Free Arm VM (2 OCPUs, 12 GB of memory). Capacity errors are common and sign-up may ask for a card, so ask the user first. Build Arm-compatible images.
3. **Optional live model:** a Gradio Space on Hugging Face ZeroGPU. Free accounts older than 30 days can host up to 2, but some users report not being offered it.

**Do not plan around a free Hugging Face Docker or CPU Space.** Creating one now requires a paid plan. Model and dataset repositories remain free.

The site must detect an unreachable API and fall back to precomputed results, labelled as such. Recheck provider limits before starting this phase.

## 13. Build phases

Finish each phase's acceptance checks before starting the next. Stop and report to the user at every phase boundary.

### Phase 0: Foundation
Repo, Docker Compose with two Postgres instances and HypoPG, contracts, CLI skeleton, CI with lint, types and tests.
- [ ] One command starts everything; CI is green
- [ ] Integration test shows a HypoPG index changing a plain `EXPLAIN` plan in the sandbox

### Phase 1: Analyzer
SQL and plan parsing, detectors, `querypilot analyze`.
- [ ] Correct findings on at least 20 hand-written fixture plans
- [ ] Handles all 22 TPC-H queries without crashing

### Phase 2: Benchmark engine
Sandbox, runner, statistics, rule-based candidates, HypoPG filter.
- [ ] A/A false positive rate is under 5%
- [ ] Finds and proves a helpful index for a known slow query
- [ ] No leftover indexes after a crash (integration test)

**Milestone A: a useful tool with no ML.**

### Phase 3: Dataset
Schema and query generators, labelling pipeline, splits, dataset card.
- [ ] Pilot of 200 queries reviewed with the user before scaling up
- [ ] Interrupting and resuming loses at most one query
- [ ] Leakage test passes
- [ ] Contains a meaningful share of "no index helps" examples

### Phase 4: Baselines and ranker
Evaluation harness, all non-LLM baselines, LightGBM ranker.
- [ ] One command produces the validation report
- [ ] Ranker compared with HypoPG cost ranking

### Phase 5: Generator
Untuned baseline, model comparison, SFT, optional DPO, quantization, CPU serving.
- [ ] Training resumes from a checkpoint
- [ ] Fine-tuned model compared with the untuned model on validation
- [ ] CPU latency and memory measured on the developer machine

**Decision gate:** if fine-tuning does not beat the untuned model, inspect errors and data before trying a larger model. A well-explained negative result is acceptable.

### Phase 6: Optimizer and final evaluation
Workload optimizer, write-cost measurement, ablations, one test-set run.
- [ ] Greedy compared with exact solver
- [ ] Recommended sets verified by workload replay
- [ ] Final report committed to `results/`

### Phase 7: Web app
API, worker, four pages, precomputed export.
- [ ] Fully usable with the API switched off
- [ ] Works on a phone; keyboard accessible

### Phase 8: Launch
Deployment, README with architecture and results, model and dataset cards, demo video, technical write-up including failures.
- [ ] A new user can run local mode from the README alone

**Milestone B: resume-ready.**

### Stretch, in order
1. SQL rewrites with result comparison (matching rows are evidence, not proof, of equivalence)
2. Partial and expression indexes
3. GitHub Action that comments on pull requests containing slow queries

### If time runs short, cut in this order
DPO, exact solver, live API, Stack Exchange dataset. Never cut the benchmark protocol, schema-level splits or baselines.

## 14. Risks

| Risk | Response |
|---|---|
| Noisy laptop timings | A/A test, repeated baseline, run plugged in with other apps closed |
| Labelling is too slow | Smaller databases, fewer measured candidates, overnight runs |
| Model memorises schemas | Schema-level splits, varied synthetic names |
| Rules match the LLM | Report it; look at complex joins and "no index" cases, where rules are weakest |
| Free tiers change | Static demo has no backend dependency |
| Docker VM adds timing noise on macOS | Fixed VM CPU and memory, A/A calibration, record host in `environment_id` |
| Dataset licences limit publishing | Check per source in phase 3; publish only what the licence allows |

## 15. Open decisions: ask the user when reached

1. ~~Phase 0: PostgreSQL major version and repo licence~~ Decided: PostgreSQL 18, MIT licence
2. Phase 3: final dataset size, after seeing pilot timings
3. Phase 4: whether to include a frontier model baseline, with estimated cost
4. Phase 5: which base model wins the comparison
5. Phase 7: visual direction for the site
6. Phase 8: whether to run the optional live API

## 16. Resume bullets: fill in from `results/` only

- Built a PostgreSQL index advisor that verifies every recommendation by measurement, reaching [X]% hit rate at 3 on unseen schemas versus [Y]% for [baseline]
- Created a benchmark pipeline that labelled [N] queries across [M] schemas, with a [Z]% false positive rate in A/A tests
- Fine-tuned a [size] code model with QLoRA and quantized it for CPU inference at [T] s p95
- Designed a workload optimizer balancing read latency, write overhead and storage, within [G]% of an exact solver
