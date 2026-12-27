# QueryPilot

PostgreSQL index advisor: a fine-tuned LLM and rules propose indexes, a ranker orders them, and Postgres measures whether they help. Read `SPEC.md` before starting any phase; it is the source of truth.

## Working rules
- Work on one phase at a time (SPEC section 13). Start each phase with a short plan and wait for approval.
- At the end of a phase, run its acceptance checks, show the results, and stop.
- Ask before: spending money, creating accounts, adding a service, changing a decision in SPEC section 3, or widening scope.
- Raise items in SPEC section 15 when their phase begins. Recommend an option.
- If the spec is wrong or impractical, say so and propose an edit to it. Do not silently diverge.
- The user must be able to defend this project in interviews. Explain non-obvious design choices briefly, and record major ones in `docs/decisions.md`.

## Never
- Invent, estimate or hard-code a benchmark result. Every published number comes from a file in `results/`.
- Present HypoPG estimates as measured speedups.
- Look at or tune on the test split before phase 6.
- Execute SQL text produced by a model. Render DDL from a validated `IndexCandidate`.
- Accept SQL text in the public API.
- Commit secrets, raw datasets or model weights.

## Code
- Python 3.12, uv, ruff, mypy, pytest. TypeScript in strict mode.
- Modules communicate through the Pydantic contracts in SPEC section 5.
- Unit tests need no database. Integration tests use the sandbox container.
- Set and log random seeds. Long jobs must be resumable.
- Prefer simple code. No abstraction until there are two real uses.
- Check current library documentation before using a training or serving API; these change often.

## Environment
- 16 GB RAM, no NVIDIA GPU. Do not run training locally.
- Training code runs on Kaggle (2x T4, fp16, 12-hour sessions). The user starts those runs, so provide the notebook and exact steps.
- Never run two benchmarks at once.

## Git
- Remote: https://github.com/HimmatToor/QueryDatabase.git. `main` holds finished phases only.
- Each phase runs on its own branch (`phase-N-<name>`) and merges into `main` once its acceptance checks pass.
- Commit after every small, working step with a conventional message (`feat:`, `fix:`, `test:`, `docs:`, `chore:`). Lint and unit tests must pass before each commit.
- Push the phase branch after each commit so work is backed up.

## Commands
uv lives in `~/.local/bin`. Overrides for ports and passwords go in `.env` (see `.env.example`).
- `make up`: build and start both databases, then run `querypilot doctor`
- `make check`: ruff, mypy and unit tests (no database)
- `make test-integration`: integration tests against the running sandbox
- `make format`: auto-fix lint and formatting
- `make down` / `make reset`: stop the databases; `reset` also deletes their data
- `uv run querypilot --help`: CLI
- App DB on `127.0.0.1:5433`, sandbox on `127.0.0.1:5434` (roles `qp_ddl`, `qp_runner`)

## Status
Current phase: 0, not started. Update this line at each phase boundary.
