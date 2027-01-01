# Design decisions

Short records of non-obvious choices. Newest last. Each entry: what, why, and what was rejected.

## 2026-12-27: PostgreSQL 18

HypoPG 1.4.2+ supports 18 and 1.4.3+ supports 19. 18 was chosen because Dexter (a baseline) and the PGDG HypoPG packages are known to work with it, and 19 is only a few months old. PG 18 adds asynchronous I/O, so `io_method` is pinned and recorded in `environment_id`.

## 2026-12-27: MIT licence

Simple, widely recognised, and the same licence as Dexter. Apache-2.0 was the alternative; its patent grant matters little for this project.

## 2026-12-27: Generator target is a single index

Labelling measures one index at a time, so there is no measured "best set" to learn from. The generator learns the best helpful single index or an empty list. Combining indexes is the optimizer's job, where interactions are modelled and verified by replay.

## 2026-12-27: Richer `Measurement` contract

The original contract could not store timeouts, failures or retries, although the protocol requires storing every measurement. Added `query_id`, `candidate`, `status` and `attempts`, and made `speedup`/CI nullable when the status is not `ok`. Without this, failure data would be lost and the dataset would be biased toward easy queries.

## 2026-12-27: Shared and pooled baselines

Measurement order is B, C1, B, C2, B, ... for a query, so each baseline pass serves two candidates. Speedup uses both pooled baseline passes around a candidate. This roughly halves labelling time, and pooling spreads out cache drift instead of picking one side. Drift over 10% triggers a retry, capped at 3 attempts, after which the result is recorded as `unstable`.

## 2026-12-27: A/A calibration check

The "helpful" rule requires a 1.2x speedup, so an A/A test almost never flags it even if the confidence intervals are badly calibrated. The A/A report also gives the share of intervals excluding 1.0, which should be about 5%. This is the real test of the statistics.

## 2026-12-27: Exact optimizer uses a facility-location model

CP-SAT cannot evaluate an exponential number of index sets. The exact solver assumes each read query is served by its single best index in the chosen set, using cached per-(query, index) savings. Greedy uses real per-set HypoPG costs. Replay of the final set measures how much the assumption costs.

## 2026-12-27: Workload API takes query IDs in public mode

`WorkloadItem` originally held SQL text, which contradicts "the public API accepts IDs, never SQL". It now has `query_id` or `sql` (exactly one), and public mode rejects `sql`.

## 2026-12-27: Two Postgres instances

App data (jobs, results) and the sandbox are separate containers. Benchmarks need a quiet, fixed-config server with superuser-level DDL and HypoPG; mixing them with app traffic would add timing noise and widen the security boundary.

## 2026-12-27: Postgres job queue

`FOR UPDATE SKIP LOCKED` on a jobs table gives exactly-once claiming with one worker and no extra services. Redis and Celery were rejected as unnecessary for a single worker.

## 2026-12-27: Contracts are frozen and strict

All contracts reject unknown fields and are immutable. Sequences are tuples, so `IndexCandidate` is hashable and deduplicates by `key` (which ignores `source` and `INCLUDE` order). Identifiers must be lower-case unquoted Postgres names; anything else is rejected instead of quoted, which keeps rendered DDL predictable and closes off injection through names.

## 2026-12-27: Sandbox configuration

Set at server start in `docker-compose.yml` and checked by `querydatabase doctor` and the integration tests, so drift fails loudly. `autovacuum` is off for the whole sandbox rather than toggled per run: benchmark code runs `VACUUM ANALYZE` explicitly, and a background vacuum mid-measurement is exactly the noise the protocol exists to avoid. `io_method=worker` is the PG 18 default and works in every Docker VM; `io_uring` depends on the host kernel. `shared_buffers=1GB` inside a 4 GB container leaves room for the OS page cache, which Postgres also relies on.

## 2026-12-27: Least-privilege sandbox roles

`qp_ddl` owns benchmark tables, because `CREATE INDEX` requires ownership. `qp_runner` reads only (`pg_read_all_data`, read-only transactions by default) with a 30 s `statement_timeout`, so query runs cannot change data even if a bug passes them write SQL.

## 2026-12-27: Findings need EXPLAIN ANALYZE

Severity is a share of measured execution time, and three of the five detectors (misestimate, disk sort, nested-loop blowup) need actual row counts or sort details. The parser accepts plain `EXPLAIN` plans, but detectors return nothing for them rather than guessing from costs. When `ANALYZE` hits the statement timeout, `analyze` falls back to a plain plan and says so.

## 2026-12-27: Detector rules

Thresholds live at the top of `analyzer/detectors.py`. Severity is exclusive time share for scans and sorts, and inclusive share for misestimates and nested loops, whose cost lands in their children.

| Finding | Rule |
|---|---|
| `seq_scan` | Filtered sequential scan reading at least 10k rows per loop and keeping under 5% |
| `filter_after_scan` | Index or bitmap scan where filter plus recheck removes at least 10x the rows returned, and at least 1,000 rows in total |
| `row_misestimate` | Estimated vs actual rows per loop differ by at least 10x, the larger is at least 100, and no child is already flagged (misestimates cascade upward). Below a `Limit` or on the inner side of a semi/anti join, only underestimates count, because those nodes stop early by design (found by the `top_n_no_index` fixture); sorts, hashes and plain/hashed aggregates read all input, so they end that zone (found on TPC-H Q18). Only scans and nodes below a join are flagged, since nothing chooses a plan from a final aggregate's group count (TPC-H Q7 and Q8) |
| `disk_sort` | Sort or incremental sort with `Sort Space Type = Disk` |
| `nested_loop_blowup` | Nested loop whose inner side runs at least 1,000 times with no index scan in it |

Known gaps: `ORDER BY ... LIMIT` that an index would satisfy, and hash joins that spill, are not flagged in v1.

## 2026-12-27: Fixtures are built, not hand-typed

Writing plan JSON by hand produces plans Postgres would never emit. Each fixture is captured from a small sandbox table built to trigger (or deliberately avoid) one problem, and its expected findings come from how the case was built, not from running the detectors. Negative cases are included so a detector that fires on everything fails the tests.

## 2026-12-27: TPC-H via DuckDB

DuckDB's `tpch` extension runs the official `dbgen` logic in-process, so there is no C toolchain to build. Data is generated locally and never committed. Tables get primary keys only, so the advisor has real work to do. Q15 uses its standard CTE variant because the view variant needs DDL in the read-only runner role.

## 2026-12-27: Benchmark indexes live only inside a transaction

A candidate pass opens a transaction, runs `CREATE INDEX` and `ANALYZE` as `qp_ddl`, switches to `SET LOCAL ROLE qp_runner` with a 30 s `statement_timeout`, times the query, and always rolls back. Postgres DDL is transactional, so the index disappears on rollback, on a statement timeout, or when the client crashes (the server aborts the dead session's transaction). Cleanup code that runs "after a crash" is exactly the code that does not run, so this design avoids needing it. The integration test kills a client with SIGKILL while its index exists and checks the catalog. Baseline passes run the same way (a transaction as `qp_runner`, rolled back), so the only difference between the sides is the index. Trade-offs: the table is share-locked during a pass (fine in a single-user sandbox), and timed queries cannot write anything, which `test_timed_queries_cannot_write` checks.

## 2026-12-27: One benchmark at a time via an advisory lock

Each benchmark holds `pg_try_advisory_lock` on the sandbox for its whole run. A second benchmark fails immediately instead of silently sharing the machine. Session advisory locks are released by Postgres if the client dies, so a crash cannot leave the sandbox locked.

## 2026-12-27: Bootstrap of the median ratio

The interval resamples the pooled baselines (14 runs) and the candidate (7 runs) independently, 10,000 times, with a logged seed. In simulation with identical noise it excludes 1.0 in 2.6% to 3.9% of A/A trials, a little conservative, as expected for medians of small samples. Real machines add drift that simulation cannot, which is why the protocol also runs a hardware A/A test.

## 2026-12-27: A/A trials build an unused index

An A/A trial is the full protocol with a decoy index on a column the query never filters, joins, groups or sorts on. This keeps the cache disruption of a real index build, which a no-op comparison would miss. Trials where the planner uses the decoy anyway (for example for an index-only scan) are reported and excluded from the rates, not hidden.

## 2026-12-27: Rule candidates before HypoPG

Rules propose at most 20 candidates per query (equality-then-range composites, join-first composites for nested loops, ORDER BY and GROUP BY matches, single columns, and one covering variant), skipping anything an existing index covers as a prefix. HypoPG keeps a candidate only if the planner uses it and its estimated total cost falls by at least 10%. The estimated cost ratio is stored as a ranker feature and labelled as an estimate in every output.

## 2026-12-27: Intervals include pass-level noise (A/A calibration fix)

The first hardware A/A run (`results/phase2/aa_test.json`, 88 valid trials) had a 0% helpful rate but the 95% interval excluded 1.0 in 14.8% of trials. Runs within a pass are correlated: the whole pass shifts with cache state, the Docker VM and CPU clock, and a bootstrap over runs cannot see that. More runs would make it worse, since they narrow the within-pass interval while the pass shift stays.

Fix: a two-part pass-noise model, sigma_log(t) = sqrt((a / t)^2 + r^2), with a fixed jitter `a` in ms and a relative drift `r`, fitted by iteratively reweighted least squares to the two baseline passes around every A/A trial (`querydatabase noise-profile`, written to `results/noise_profile.json`). A single global sigma was rejected: the 1.4 ms query's 25% pass noise would have inflated every interval about tenfold. The interval adds sigma_c^2 + sigma_b^2 / passes to each side of the bootstrap interval in log space. The fit is checked on a fresh A/A run with a new seed, not on the data it was fitted to.

## 2026-12-27: Drift fallback compares with the faster baseline pass

The first Q17 run (`results/phase2/tpch_q17.json`) measured about 55 ms with the index against a 16-21 s baseline, but the first baseline pass slowed mid-pass, so all 3 attempts exceeded 10% drift and it was recorded as unstable. After the retries, the candidate is now compared with the faster baseline pass only, which can only understate the speedup; if it is still helpful the measurement is `ok` with `baseline_basis = "faster_pass"`, otherwise `unstable`. Drift also needs to exceed 1 ms, because sub-millisecond jitter is scheduler noise and such queries can never save the required 5 ms.

## 2026-12-27: Procedural synthetic schemas, one domain each

24 schemas, one per domain (commerce, clinic, logistics, ...), each with a seeded structure: 2-5 dimension tables (some small, some snowflaked), 1-3 fact tables with skewed foreign keys, sometimes a child table, and per-schema synonym choices for column names (`status`/`state`/`stage`, `created_at`/`logged_at`, ...). Columns cover uniform and power-law categories, a correlated pair (country from region, with noise), recency-skewed dates, lognormal amounts, nullable dates and free text; about 30% of fact foreign keys already have an index, so "already indexed" cases occur naturally. Data is generated in Postgres from `hashint8extended(row, salt)`, so a schema rebuilds identically from its seed. One domain per schema means the schema-level split also separates domains; variants of one template in different splits would have leaked structure.

## 2026-12-27: Query generation from catalog metadata

The generator reads columns, `pg_stats` and foreign keys, so it works unchanged on synthetic schemas, TPC-H (relationships supplied as metadata, not constraints, because Postgres uses FK constraints in join estimates) and later JOB and Stack Exchange. Ten shapes: point, conjunction, IN list, top-N, aggregate, join, join chain, EXISTS / NOT EXISTS, IS [NOT] NULL and LIKE prefix. Values come from a `TABLESAMPLE SYSTEM ... REPEATABLE` sample, so selectivity spreads widely and reruns match. Primary keys are never filtered (already indexed, so they teach nothing) and foreign keys only get equality filters. The sandbox collation is `en_US.utf8`, so `LIKE 'x%'` cannot use a plain B-tree: those queries are genuine "no B-tree helps" examples.

## 2026-12-27: Dataset size is about 4,000 labelled queries

The 200-query pilot (`results/phase3/pilot_report.json`) took 25.6 s per query on average: about 16 s on synthetic schemas and 55 s on TPC-H SF1, where a few slow queries dominate. Of the measured queries, 31% of those at 5 ms or more had no helpful index (target 20-50%), and 0.5% of measurements were unstable. HypoPG's top estimate was the measured best for only 51% of improvable queries, which is why the labeller measures the top 8 instead of trusting estimates.

Target: 165 attempted queries per synthetic schema (24 schemas), 300 for TPC-H SF1, the 113 original JOB queries and about 150 generated Stack Exchange queries. After the 10% fast-query cap and the 10 s limit this gives roughly 4,000 labelled queries, the middle of the spec's 3,000-5,000 range. The pilot-based projection is about 25 hours of labelling, run over two or three nights; labelling resumes after interruption. 3,000 was rejected as thin for fine-tuning, and 5,000 as an extra night for little gain at this stage.

Join Order Benchmark uses its own 113 queries rather than generated ones, because they are the reason the benchmark is credible: many-way joins on real, correlated data. It is loaded only if it fits under about 5 GB on disk, and IMDB-derived rows are never published (non-commercial licence). Stack Exchange uses the last official dump (April 2024, archive.org), not later community reuploads, one of which was reported to contain watermark rows.

## 2026-12-27: Full JOB despite the 5 GB guideline

The IMDB snapshot loads at 7.39 GB with primary keys (`data/job.manifest.json`); `cast_info` alone is 2.9 GB. The 5 GB guideline exists because Postgres gets about 4 GB of RAM, so larger tables do not stay cached and timings get noisier. JOB is kept unchanged anyway: subsetting the data would change what its 113 queries measure and break comparison with published results. It is test-only, queries over the 10 s cap are skipped and counted, and drift checks mark noisy measurements unstable. An A/A check on one JOB query (decoy index, no labels) confirms the pass-noise model still holds at this size.

## 2026-12-30: Phase 4 baselines: Dexter in, frontier model out

The optional frontier-model baseline is not included. At Opus 5.5 batch prices it was projected at about $14-32 for validation and test, and it would send schemas and queries to an external service; the spec lists it as optional. Dexter, the existing open-source advisor, runs from its official Docker image as a one-off container in suggest-only mode against the sandbox, so it adds no permanent service and never builds a real index.

Picks that no labelling run measured (common for Rules only and Dexter, which are not limited to the measured pool) are measured on the validation split with the labelling protocol (`eval --measure-missing`), so every method is scored on measured times. Until they are measured they count as unknown, never as hits.

## 2026-12-30: Evaluation metrics and the shared 5 ms rule

Every method gets a budget of 3 picks per query. Hit@k counts improvable queries (a measured helpful index exists) with a helpful pick in the first k. Regret is the share of the best measured time saving (1 - 1/speedup) that the first pick loses, floored so it lies in [0, 1]. Because saving compresses large speedups (10x and 20x save 90% and 95%), the report also gives the speedup shortfall: the geometric mean of best speedup over the first pick's speedup. The false-positive rate is the share of unimprovable queries that got any pick. Intervals are percentile bootstraps over queries (2,000 resamples, seeded); ranker and HypoPG are compared with a paired bootstrap on the same queries.

All methods except "no new index" skip queries that ran under 5 ms: by definition no index can save the 5 ms that "helpful" needs, so this is a rule of the advisor rather than something any method should get credit for learning.

## 2026-12-30: Ranker tuning without touching validation

The ranker (LightGBM LambdaMART, native API, deterministic, one thread) is trained on measured candidates only, grouped by query, with relevance 0 (not helpful), 1 (below 2x), 2 (2x to 10x), 3 (10x or more). Unstable measurements are left out. Features are the SPEC section 8 list computed from the record and table statistics, with no schema or table identifiers; index size is an estimate from row count and column types.

Hyperparameters and the "recommend nothing" threshold on the top score are chosen by 5-fold cross-validation on train that keeps each schema in one fold, maximising 0.5 * hit@1 + 0.5 * (1 - false-positive rate). The objective weighs finding a helpful index and staying quiet equally, which matches the two ways the advisor can be wrong. HypoPG's cost-ratio cut-off is tuned on train with the same objective, so the comparison is not a tuned model against an untuned rule; the fixed 0.9 cut-off is reported too. Validation is only scored, once tuning is done.

Within cross-validation the ranker ranks only measured candidates, since other picks cannot be scored. On validation it ranks every candidate, as it would in use, and its unmeasured picks are measured by `eval --measure-missing`. A "measured pool" variant is reported alongside, as the like-for-like comparison with HypoPG, whose top picks were always measured because HypoPG chose most of the measured pool.

## 2026-12-30: Environment check for extra measurements ignores ANALYZE's row estimate

`eval --measure-missing` refuses to time anything if the sandbox differs from when a schema was labelled. Its first run stopped on syn_hotel: the stored `environment_id` no longer matched. The cause is `pg_class.reltuples`, part of the fingerprint. Every candidate pass runs ANALYZE inside a transaction that is rolled back, but ANALYZE updates `reltuples` in place, so the rollback does not undo it; for tables larger than ANALYZE's 30,000-row sample (syn_hotel's 4.8M-row `booking`) the estimate wanders while the data does not change. Rebuilding the fingerprint with the row estimates saved at labelling time (`data/labels/<schema>.tables.json`) reproduced syn_hotel's stored id exactly, which shows Postgres, HypoPG, settings, host and every relation's size in pages are unchanged.

The check now does exactly that rebuild and still requires an exact match, rather than being loosened or skipped. The fingerprint definition is unchanged so stored labels keep their ids. The drift is in an estimate of a few rows in millions, too small to change plans in practice; a future fingerprint should use relation pages, not `reltuples`.

## 2026-12-30: Phase 4 result: the ranker is kept, as a better "when to recommend" decision

From `results/phase4/validation_report.json` (407 validation queries on 3 unseen schemas, 250 improvable; every pick measured, 282 of them by `eval --measure-missing`). On the tuning objective fixed before validation was scored (0.5 * hit@1 + 0.5 * (1 - false-positive rate)), the ranker scores 0.865 against 0.786 for HypoPG cost with its tuned cut-off and 0.775 with the default 0.9 cut-off; paired bootstrap differences are +0.079 [0.046, 0.114] and +0.090 [0.054, 0.128]. Against the tuned cut-off, hit@1 is the same (+0.012, interval spans 0) with half the false positives (0.146 against 0.293). Against the default cut-off it is a trade: hit@1 is 0.056 lower (interval excludes 0) and the false-positive rate 0.236 lower.

So the ranker beats HypoPG cost on the stated objective and is used in the pipeline, but its gain is mainly in deciding when to recommend nothing, not in ordering candidates: its largest feature by gain is the HypoPG cost ratio relative to the query's best estimate, and every pick it made on validation was one labelling had measured. This is reported as it is rather than as a better ranking. Dexter scores 0.720 (hit@1 0.656, false-positive rate 0.217).

## 2026-12-30: Phase 5 starts with Qwen2.5-Coder-1.5B-Instruct; CPU runtime is llama-cpp-python

The generator is Qwen2.5-Coder-1.5B-Instruct (Apache 2.0, 1.54B parameters, checked on the model card). The comparison with Qwen3.5-2B that SPEC section 3 asks for before the main run is deferred, not dropped: its model card lists it as an image-text-to-text model with mostly linear-attention layers, released in bf16, which T4s cannot run natively, and it has about 50% more parameters to serve on CPU. If the 1.5B model falls short, Qwen3.5-2B is the first thing to try, with an fp16 smoke test first.

CPU inference uses llama-cpp-python 0.3.38 (pinned), in process, with JSON-schema constrained output and `n_gpu_layers=0`. The package forces Metal on for every Mac build; Metal kernels compile once (about 37 s) and are then cached by macOS, and inference stays on the CPU. On this machine the build needs `CMAKE_ARGS="-DCMAKE_CXX_FLAGS=-nostdinc++ -isystem $(xcrun --show-sdk-path)/usr/include/c++/v1"`, because a stale, partial `CommandLineTools/usr/include/c++/v1` from an older Command Line Tools install shadows the SDK's C++ headers.

## 2026-12-30: llama.cpp op offload is off

The first CPU test of the untuned model returned the same placeholder answer for every query. Plain completions were correct, chat prompts with a system turn were not, and the failure depended on prompt length. llama.cpp offloads large batched operations (prompt processing) to an available GPU backend even with `n_gpu_layers=0`, and the Metal backend on this Intel Iris GPU gave wrong results. With `op_offload=False` (and `offload_kqv=False`) everything runs on the CPU, as SPEC section 2 requires, and outputs are correct; prompt batch size 16 also fixed it, which confirms the cause. Development check on 8 validation queries with Qwen's official Q4_K_M file: all outputs valid, 3.4-6.4 s each. Reported numbers will use the GGUF files exported by our own notebook.

## 2026-12-31: Phase 5 result: fine-tuning works; the generator is not yet used well by the pipeline

Training (`results/phase5/training_run.json`): QLoRA on 2,966 train examples, 3 epochs, 558 steps on one T4 over two Kaggle sessions. The second session resumed from checkpoint-100 (`resumed_from_checkpoint: true`, steps 50 and 100 carry session 1's eval losses). Validation loss fell from 0.113 to 0.066; checkpoint-500 was best and was exported. GGUF hashes are in `results/phase5/gguf_sha256.json`.

From `results/phase5/validation_report.json` (407 validation queries, 257 improvable; every pick measured, 521 by `eval --measure-missing`). Measuring the generators' picks found helpful indexes on 7 queries that labelling had marked unimprovable, so phase 4 methods score slightly lower here than in the phase 4 report; both reports are kept as written.

- Fine-tuned against untuned (both Q4_K_M): balanced score 0.859 against 0.437, difference +0.422 [0.366, 0.474]. Hit@1 0.938 against 0.580; false-positive rate 0.220 against 0.707. The untuned model always proposes something and 2.2% of its outputs fail validation; the fine-tuned model learned to answer "no index" and every output is valid. The decision gate passes.
- Quantization: F16 against Q4_K_M, balanced score +0.017 [-0.005, 0.041]. No clear loss overall; Q4 recommends a little more often (false-positive rate +0.053 [0.020, 0.092] against F16). Q4 is kept for serving: p95 latency 7.8 s against 12.7 s and peak memory 2.0 GB against 3.3 GB on this machine (Intel Mac, CPU only).
- Generator alone against the ranker: the same balanced score (-0.001 [-0.045, 0.048]) by a different route. The generator finds the helpful index more often (hit@1 +0.086 [0.049, 0.126], regret -0.083) but recommends on more unimprovable queries (false-positive rate +0.087 [0.006, 0.167]).
- Pipeline (the phase 4 ranker over rule and generator candidates) against the ranker alone: +0.008 [0.000, 0.018], with lower regret (-0.019 [-0.036, -0.004]). The fine-tuned generator adds no more to the pipeline than the untuned one (+0.002 [-0.006, 0.010]). The ranker was trained only on rule and random candidates, so it does not know how far to trust an LLM candidate and keeps most of the generator's better first picks out of the top spot.

DPO is not run: SFT already passes the gate, and the open question is how the ranker and generator are combined, not the generator itself. How to combine them (for example, retraining the ranker with generator candidates as features or candidates, which needs out-of-fold generator predictions on train) is left for when the pipeline is assembled.

## 2026-12-31: Qwen3.5-2B comparison dropped; the generator stays at 1.5B

SPEC section 15 item 4 is closed with Qwen2.5-Coder-1.5B-Instruct. The deferred Qwen3.5-2B comparison is dropped because the 1.5B model passed the decision gate by a wide margin, its Q4_K_M build already serves within 2 GB and 7.8 s p95 on CPU, and the remaining gap is in how the ranker uses its candidates, which a larger generator would not fix. SPEC section 3 is updated to match.

## 2026-12-31: Phase 6 advisor: the ranker and the generator must agree

Phase 5 showed the ranker barely uses generator candidates when it ranks them with rule candidates. Instead of retraining it (which needs out-of-fold generator predictions on train, about 10 GPU hours), the two are combined by a fixed rule. Two variants were declared in code before either was scored:

- gated: recommend only when the ranker (over rule and generator candidates) would; the generator's picks go first and the ranker's fill the budget.
- gated strict: as gated, but also recommend nothing when the generator answers "no index".

The rule was to keep the variant with the higher balanced score on validation. From `results/phase6/validation_report.json`: gated strict with the fine-tuned Q4 generator scores 0.914 [0.888, 0.939], gated 0.871. Against the ranker alone the difference is +0.055 [0.030, 0.083]: the false-positive rate falls from 0.133 to 0.047 and hit@1 is 0.875 against 0.852 (+0.023, interval spans 0). Against the generator alone it is +0.056 [0.022, 0.091], trading hit@1 (0.875 against 0.938) for far fewer false positives (0.047 against 0.220). Requiring agreement works because the two models make different mistakes on unimprovable queries.

This is a choice made on validation, among two variants and three generator files, so its validation score is optimistic; the single test-split run gives the unbiased number. The "without plan input" ablation is skipped by the user's choice: it needs a separately trained generator.

## 2026-12-31: The advisor uses the labelling candidate pool, random variations included

`recommend` now runs the whole advisor (`src/querydatabase/advisor.py`): rule candidates, 10 random valid variations over the query's referenced columns, and the generator's answer, all estimated with HypoPG, then ranked and combined by agreement. The frozen settings (model file hashes, ranker threshold, combination) are in `config/advisor.json`, and the advisor refuses model files whose hash differs.

The random variations exist to keep labels from inheriting HypoPG's blind spots, but on validation 90 of the ranker's 252 first picks came from them, so leaving them out at serving time would serve a different method from the one evaluated. The advisor generates them with the same function, seeded from the query text so the same query gets the same advice. `recommend --rules-only` keeps the earlier estimates-only behaviour, which needs no model files.

## 2026-12-31: Workload optimizer design

`querydatabase optimize run` runs one experiment per schema (`src/querydatabase/optimizer/`), resumable after every pass:

- Reads: a seeded sample of 20 labelled queries with a probe time of at most 2 s, so a replay pass takes minutes (labelled queries go up to 10 s). Candidates are the frozen advisor's picks for them.
- Writes: generated from the catalog for every table that has a candidate: an INSERT copying up to 100 rows under new ids, an UPDATE of one seeded column on up to 100 rows, and a DELETE of up to 100 rows where no foreign key points at the table. They run as qp_ddl (qp_runner is read-only), never from user or model text, and each timed run is undone by a savepoint inside a pass that is rolled back. In PostgreSQL a DELETE leaves index cleanup to VACUUM, so its measured overhead should be near zero.
- Write cost: per table, passes B, C1, B, C2, ... over its writes; an index's cost is its pass median minus the pooled baselines around it, floored at 0 in the objective (an index cannot make a write faster; negative values are noise).
- Read cost: read_ms(q, S) = base_ms(q) * (HypoPG cost ratio with all of S) ^ b, with base_ms from the workload's measured baseline pass. b is fitted on train labelling measurements (`results/phase6/calibration.json`): b = 0.554 from 11,147 measurements, median absolute log error 0.48 on train and 0.46 on validation, against 0.64 and 0.65 with b = 1. HypoPG overstates savings: a cost ratio of 0.1 means a measured time ratio of about 0.28. The error is still a factor of about 1.6, which is why every chosen set is replayed.
- Mixes: reads take 90%, 50% or 10% of the baseline workload's time; each read runs once per period and every write equally often. Mixing by execution counts made writes irrelevant (a read takes hundreds of ms, an index adds about 1 ms to a write batch). Budgets: one third and two thirds of the bytes greedy uses with no limit, and unlimited, so the budget always binds. A 4-query trial on syn_hotel (discarded) showed that fixed shares of table size did not: at 5% no candidate fit.
- Methods: greedy on true set costs, CP-SAT on the facility-location model (one worker, fixed seed, 60 s limit; an index that changes nothing costs it a microsecond so it is never chosen), each query's first advisor pick within the budget, and greedy ignoring writes. All are scored by the same set objective and replayed.
- Replay: B, S1, B, S2, B, ... over the whole workload; the measured net saving is the weighted difference of medians against the pooled baselines around each set, with a 95% interval from resampled runs plus the pass-noise model.

Write passes change the sandbox in two ways that are not rolled back. A rolled-back INSERT still extends the table file and leaves dead rows, so each pass ends with `VACUUM (INDEX_CLEANUP ON)` on the written tables: it removes them and trims the table back (without INDEX_CLEANUP ON, VACUUM may skip index cleanup when there are few dead rows, and then cannot trim). B-tree indexes keep pages they grew into, though, so an experiment's resume check uses table sizes and index names, not index sizes. A smoke test of the write statements on `syn_hotel` changed its primary-key index sizes before this was understood, so `syn_hotel` no longer matches its labelling fingerprint; its validation measurements were already complete. For the test split, the per-query `eval --measure-missing` run (which checks the labelling fingerprint) therefore runs before the workload experiments.

The same trial showed that when writes dominate, the replay can measure far more write cost than the separate write passes predict (one set: predicted -1.5 s, measured -21.7 s per period). A likely cause is cache pressure: in the replay the writes follow heavy reads, so index pages have been evicted. The replay is the measurement that counts; reports show predicted and measured side by side.

## 2026-12-31: Validation workload results and advisor latency

From `results/phase6/validation_workloads.json` (3 synthetic schemas x 3 mixes x 3 budgets = 27 instances; a set counts as a verified gain or loss when its measured 95% interval excludes 0):

- Write awareness matters: greedy and exact have no verified losses (8 and 9 verified gains). Each query's first advisor pick has 2 verified losses and greedy ignoring writes has 4, all in write-heavy mixes.
- Greedy and exact (CP-SAT, optimal on all 27) choose the same set in 15 instances. Where they differ, exact scores higher on greedy's own set objective in 11 of 12, despite optimizing the simpler facility-location model; measured differences go both ways and are within noise.
- Measured over predicted net saving has median 0.80 across 104 replayed sets.
- Write-heavy replays are very noisy (intervals around +/-10 s per period), so the summed measured net saving across instances is dominated by noise and is not a headline number; the verified counts are.

`results/phase6/latency.json` (50 validation queries, machine idle): the whole advisor takes p50 5.8 s, p95 10.1 s on CPU, almost all of it generation (p50 5.2 s, p95 8.7 s); peak RSS 2.4 GB. Earlier runs, including the phase 5 generator latencies, were not always on an idle machine, so these are the latency numbers to report.

## 2027-01-01: Test-split results

The single test-split run (after tag `advisor-freeze`) is summarized in `results/phase6/final_report.md`, generated by `scripts/final_report.py` from the result files. After the run, the report gained per-dataset groupings (synthetic, job, stackexchange), which SPEC section 11 asks for; the report was rebuilt from the same stored measurements, and every number already in it came out identical. Nothing was tuned or re-measured.

What the test split says, reported as it came out:

- The advisor's validation advantage over the ranker alone did not hold. On test it scores 0.765 [0.734, 0.796] against the ranker's 0.786, a difference of -0.021 [-0.049, +0.007]; on validation the difference was +0.055. Requiring agreement still cuts false positives (0.136 against 0.210) but costs hit@1 (0.666 against 0.782).
- The gap comes from the datasets unlike the training data. On the held-out synthetic schemas the advisor is ahead of the ranker (+0.023 [-0.011, +0.057]) and well ahead of HypoPG tuned (+0.089) and Dexter (+0.142). On Stack Exchange it is behind the ranker (-0.032 [-0.058, -0.010]). On JOB the fine-tuned generator does no better than the first rule candidate (both 0.125), so the gate vetoes most of the ranker's good picks (hit@1 0.219 against 0.656). The generator was trained on synthetic schemas only and does not generalize to JOB's schema and query shapes.
- Fine-tuning helps wherever the generator is used: fine-tuned minus untuned generator +0.338 [+0.300, +0.380], and the advisor rule with the fine-tuned generator beats it with the untuned one by +0.152.
- The ranker beats the tuned HypoPG threshold on test (+0.047 [+0.017, +0.076]), as it did on validation.
- The workload optimizer result holds: on 36 test instances, greedy and exact have no verified losses, against 7 for first picks and 6 for greedy ignoring writes.

The advisor stays frozen as tested. A rule that falls back to the ranker when the generator is out of its domain is an obvious next step, but choosing it now would be tuning on the test split, so it is left as future work.

## 2027-01-01: Web app visual direction and landing page

The site uses a dark developer-tool style (near-black background, one accent colour, monospace for SQL and numbers, dense tables), with a light mode. It is an original design, not modelled on any company's branding. The user chose it over a light editorial style and a gradient SaaS style.

The SPEC's four pages (Playground, Workload simulator, Results, How it works) get a landing page in front of them, by the user's choice: a hero, a small demo, headline numbers read from `results/`, and links into the pages.

The site is meant to look like a real product, but it makes no claim it cannot back: no testimonials, customer logos, usage counts, pricing or email sign-up. Every number on it comes from a file in `results/` or from the precomputed export, measured numbers are labelled as measured and estimates as estimates, and the Results page shows where QueryDatabase loses (JOB).

## 2027-01-01: API and worker

`querydatabase serve` runs the API (`src/querydatabase/api/`) and `querydatabase worker` the job runner. Both modes serve only the preset databases and queries in the site export: requests name them by ID, the server looks the SQL up itself, and request bodies reject unknown fields, so no SQL text from a client reaches the database. `POST /workloads/optimize` uses the `WorkloadItem` contract and rejects items that carry `sql`.

- Public mode: precomputed analysis, recommendations and measurements; benchmarks and jobs return 403. Live inference is off by default (`QD_LIVE_INFERENCE=1` turns it on) because one advisor call takes about 6 s of CPU; calls run one at a time.
- Local mode adds live `EXPLAIN ANALYZE` of preset queries and queued benchmarks of any valid candidate for them.
- The queue is a `jobs` table in the app database claimed with `FOR UPDATE SKIP LOCKED`; a job a dead worker left running is requeued when a worker starts. The worker also takes the sandbox benchmark lock, so a job and a CLI benchmark can never run at once.
- Workload optimization runs greedy live on calibrated HypoPG estimates with the caller's weights, and returns them as predictions. It needs the sandbox and the local experiment state, so a deployment without them answers 503 and the site uses its precomputed grid.
- POST requests are rate limited per client (30 a minute by default) in memory, which is enough for one API process.

Custom SQL stays in the CLI (`analyze --sql`, `recommend --sql`) rather than the local-mode API. Accepting SQL over HTTP, even only locally, would need a second request path and UI kept apart from the public one; the CLI already covers custom schemas and queries.

## 2027-01-01: Web app stack and featured queries

`web/` is Vite, React 19 and TypeScript in strict mode, with Tailwind CSS, Radix primitives for the slider, React Flow for plan trees and hand-written SVG charts, served as static files with hash routing so it runs on GitHub Pages. Its TypeScript types are generated from the Pydantic export models' JSON schema (`querydatabase export schema`, then `npm run types`), so the site and the export cannot drift apart silently.

- Vite 6 rather than 7: Vite 7 needs Node 22.12 and this machine has 22.2. Vite 6 still receives fixes.
- No Vitest. Vitest 3 carries published advisories (critical ones in its tinypool dependency) and Vitest 4 fails to install with this npm version, so Playwright's runner covers both the browser tests and the few logic tests.
- The browser tests run against the production build with no API on desktop and phone viewports: every page loads without errors or outside requests, nothing scrolls sideways, axe finds no serious or critical violations in either theme, and the navigation, sliders, tabs and query picker work from the keyboard.
- Chart colours are the dataviz reference steps, checked with its palette validator against the site's own surfaces; every chart has a table view, and status colours always come with an icon and a label.

The Playground features 12 queries per test database, a seeded sample stratified by the advisor's verdict (correct pick, missed, correctly no index, false positive) in proportion to how often each occurs, so a database where the advisor does badly (JOB) shows mostly failures. The landing page's example is the featured correct pick with the median measured speedup, not the best one.
