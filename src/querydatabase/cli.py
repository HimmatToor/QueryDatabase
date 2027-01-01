"""Command-line entry point: `querydatabase <command>`."""

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import psycopg
import typer

from querydatabase import __version__
from querydatabase.catalog import load_catalog
from querydatabase.config import SANDBOX_SETTINGS, Settings
from querydatabase.contracts import Analysis, IndexCandidate

app = typer.Typer(no_args_is_help=True, add_completion=False, help="PostgreSQL index advisor.")
load_app = typer.Typer(no_args_is_help=True, help="Load benchmark datasets into the sandbox.")
app.add_typer(load_app, name="load")
datagen_app = typer.Typer(no_args_is_help=True, help="Generate dataset workloads.")
app.add_typer(datagen_app, name="datagen")
generator_app = typer.Typer(no_args_is_help=True, help="LLM candidate generator.")
app.add_typer(generator_app, name="generator")
optimize_app = typer.Typer(no_args_is_help=True, help="Workload index-set optimizer.")
app.add_typer(optimize_app, name="optimize")
export_app = typer.Typer(no_args_is_help=True, help="Precomputed data for the static site.")
app.add_typer(export_app, name="export")

DATA_DIR = Path("data")
RAW_DIR = DATA_DIR / "raw"  # third-party downloads; ignored by git

SqlOption = Annotated[Path, typer.Option("--sql", help="File with one SELECT.")]
SchemaOption = Annotated[str, typer.Option(help="Schema the query runs against.")]
SeedOption = Annotated[int, typer.Option(help="Seed for bootstrap resampling.")]
OutOption = Annotated[Path | None, typer.Option("--out", help="Write results JSON here.")]
NoiseOption = Annotated[
    Path, typer.Option("--noise", help="Pass-level noise profile from `noise-profile`.")
]
NOISE_PROFILE = Path("results/noise_profile.json")


def _noise(path: Path) -> tuple[tuple[float, float] | None, dict[str, Any] | None]:
    from querydatabase.benchmark import noise

    profile = noise.load(path)
    if profile is None:
        typer.echo(f"no noise profile at {path}: intervals cover within-pass noise only", err=True)
        return None, None
    model = (float(profile["absolute_ms"]), float(profile["relative"]))
    return model, profile | {"path": str(path)}


@app.callback()
def main() -> None:
    """QueryDatabase: models propose, Postgres decides."""


@load_app.command("tpch")
def load_tpch(
    sf: Annotated[float, typer.Option(help="TPC-H scale factor (1 is about 1 GB).")] = 0.1,
    schema: Annotated[str, typer.Option(help="Target schema; the dataset uses tpch_sf1.")] = "tpch",
) -> None:
    """Generate TPC-H locally and load it into a schema (replaces existing data)."""
    from querydatabase.datasets import tpch

    counts = tpch.load(Settings.from_env().sandbox_ddl_dsn, sf, DATA_DIR, schema)
    for table, rows in counts.items():
        typer.echo(f"{table:<10} {rows:>10,}")


@load_app.command("synthetic")
def load_synthetic(
    domains: Annotated[
        list[str] | None, typer.Argument(help="Domains to load, e.g. clinic banking. Default: all.")
    ] = None,
    seed: Annotated[int, typer.Option(help="Generator seed.")] = 2026,
    scale: Annotated[float, typer.Option(help="Row-count scale; 1.0 for the dataset.")] = 1.0,
) -> None:
    """Generate synthetic schemas (syn_<domain>) and load them into the sandbox."""
    from querydatabase.datagen.schemas import DOMAINS, generate
    from querydatabase.datasets import synthetic

    dsn = Settings.from_env().sandbox_ddl_dsn
    for domain in domains or list(DOMAINS):
        if domain not in DOMAINS:
            raise typer.BadParameter(f"unknown domain {domain!r}")
        manifest = synthetic.load(dsn, generate(domain, seed, scale), manifest_dir=DATA_DIR)
        size = manifest["bytes"] / 1e9
        typer.echo(f"{manifest['schema']:<22} {size:5.2f} GB  {manifest['load_seconds']:6.1f} s")


@load_app.command("job")
def load_job() -> None:
    """Download and load the Join Order Benchmark (IMDB) and write its 113-query workload."""
    from querydatabase.datagen import queries
    from querydatabase.datasets import job

    manifest = job.load(Settings.from_env().sandbox_ddl_dsn, RAW_DIR / "job", DATA_DIR)
    workload = job.workload(RAW_DIR / "job")
    queries.save(workload, DATA_DIR / "queries" / f"{job.SCHEMA}.jsonl")
    typer.echo(f"{job.SCHEMA} {manifest['bytes'] / 1e9:.2f} GB  {len(workload)} queries")


@load_app.command("stackexchange")
def load_stackexchange() -> None:
    """Download and load one Stack Exchange site (generate its workload with datagen queries)."""
    from querydatabase.datasets import stackexchange

    manifest = stackexchange.load(
        Settings.from_env().sandbox_ddl_dsn, RAW_DIR / "stackexchange", DATA_DIR
    )
    typer.echo(f"{stackexchange.SCHEMA} {manifest['bytes'] / 1e9:.2f} GB")
    for table, rows in manifest["row_counts"].items():
        typer.echo(f"  {table:<12} {rows:>10,}")


@datagen_app.command("queries")
def datagen_queries(
    schema: Annotated[str, typer.Option(help="Loaded schema, e.g. syn_clinic or tpch.")],
    count: Annotated[int, typer.Option(help="Number of distinct queries.")] = 200,
    seed: Annotated[int, typer.Option(help="Generator seed.")] = 2026,
) -> None:
    """Generate a query workload for a loaded schema into data/queries/<schema>.jsonl."""
    from collections import Counter

    from querydatabase.datagen import queries
    from querydatabase.datasets import stackexchange, tpch

    # Datasets without FK constraints supply their relationships as metadata.
    known: tuple[tuple[str, str, str, str], ...] = ()
    if schema.startswith(tpch.SCHEMA):
        known = tpch.FOREIGN_KEYS
    elif schema == stackexchange.SCHEMA:
        known = stackexchange.FOREIGN_KEYS
    fks = [queries.ForeignKey(*k) for k in known] if known else None
    with psycopg.connect(Settings.from_env().sandbox_runner_dsn, autocommit=True) as conn:
        generated = queries.generate(conn, schema, count, seed, fks)
    path = DATA_DIR / "queries" / f"{schema}.jsonl"
    queries.save(generated, path)
    shapes = Counter(q.shape for q in generated)
    typer.echo(f"{len(generated)} queries -> {path}  {dict(sorted(shapes.items()))}")


@app.command()
def label(
    schema: Annotated[str, typer.Option(help="Schema with a workload in data/queries/.")],
    limit: Annotated[
        int | None, typer.Option(help="Stop once this many records exist for the schema.")
    ] = None,
    seed: SeedOption = 2026,
    noise_path: NoiseOption = NOISE_PROFILE,
) -> None:
    """Label a schema's workload by measurement into data/labels/<schema>.jsonl (resumable)."""
    from querydatabase.datagen import label as labeller
    from querydatabase.datagen import queries, splits

    split = splits.load().get(schema)
    if split is None:
        raise typer.BadParameter(f"{schema} has no split in {splits.MANIFEST}")
    workload = queries.read(DATA_DIR / "queries" / f"{schema}.jsonl")
    out = DATA_DIR / "labels" / f"{schema}.jsonl"
    noise_model, _ = _noise(noise_path)
    target = min(limit or len(workload), len(workload))
    started = time.monotonic()
    done_before = len(labeller.read_records(out))
    for count, record in enumerate(
        labeller.label_schema(
            Settings.from_env().sandbox_ddl_dsn,
            schema,
            split,
            workload,
            out,
            seed=seed,
            noise=noise_model,
            limit=limit,
        ),
        start=done_before + 1,
    ):
        per_query = (time.monotonic() - started) / (count - done_before)
        eta = per_query * (target - count) / 60
        if split == "test":  # never look at test outcomes before phase 6
            typer.echo(f"[{count}/{target}] done  eta {eta:.0f} min")
            continue
        outcome = record["status"]
        if outcome == "labelled":
            best = record["label"]["speedup"]
            outcome = f"best x{best:.2f}" if best else "no index helps"
        seconds = record.get("seconds", 0.0)
        typer.echo(
            f"[{count}/{target}] {record['query_id']} {outcome:<16} {seconds:5.1f}s  "
            f"eta {eta:.0f} min"
        )


@datagen_app.command("report")
def datagen_report(
    schemas: Annotated[list[str], typer.Argument(help="Schemas whose labels to summarise.")],
    out: Annotated[Path, typer.Option(help="Report path.")] = Path(
        "results/phase3/pilot_report.json"
    ),
    planned: Annotated[int, typer.Option(help="Dataset size to project time for.")] = 4000,
) -> None:
    """Summarise labelled records (training and validation only) into a report."""
    from querydatabase.datagen import label as labeller
    from querydatabase.datagen import report

    records = [
        r for s in schemas for r in labeller.read_records(DATA_DIR / "labels" / f"{s}.jsonl")
    ]
    summary = report.summarize(records, planned)
    _write_results(out, {"summary": summary, "samples": report.samples(records)})
    typer.echo(json.dumps(summary, indent=2, default=str))


@datagen_app.command("counts")
def datagen_counts(
    out: Annotated[Path, typer.Option(help="Report path.")] = Path(
        "results/phase3/split_counts.json"
    ),
) -> None:
    """Record status counts for every labelled schema, test split included (no outcomes)."""
    from querydatabase.datagen import label as labeller
    from querydatabase.datagen import report

    records = [
        r for p in sorted((DATA_DIR / "labels").glob("*.jsonl")) for r in labeller.read_records(p)
    ]
    by_schema = report.counts(records)
    totals: dict[str, dict[str, int]] = {}
    for key, statuses in by_schema.items():
        split = totals.setdefault(key.split("/")[0], {})
        for status, n in statuses.items():
            split[status] = split.get(status, 0) + n
    _write_results(out, {"by_split": totals, "by_schema": by_schema})
    typer.echo(json.dumps(totals, indent=2))


@datagen_app.command("splits")
def datagen_splits(seed: Annotated[int, typer.Option(help="Split seed.")] = 2026) -> None:
    """Assign schemas to train/validation/test and write data/splits.manifest.json."""
    from querydatabase.datagen import splits

    manifest = splits.write_manifest(seed)
    for name in ("train", "validation", "test"):
        members = [s for s, v in manifest["splits"].items() if v == name]
        typer.echo(f"{name:<10} {len(members):>2}  {' '.join(members)}")


@datagen_app.command("leakage")
def datagen_leakage(
    out: Annotated[Path, typer.Option(help="Report path.")] = Path("results/phase3/leakage.json"),
) -> None:
    """Leakage test over every generated workload in data/queries/. Fails on any leak."""
    from querydatabase.datagen import queries, splits

    assignment = splits.load()
    workloads = [queries.read(p) for p in sorted((DATA_DIR / "queries").glob("*.jsonl"))]
    pairs = [(q.schema, q.sql) for workload in workloads for q in workload]
    columns: dict[str, set[tuple[str, str]]] = {}
    with psycopg.connect(Settings.from_env().sandbox_runner_dsn) as conn:
        for schema in sorted({s for s, _ in pairs}):
            catalog = load_catalog(conn, schema)
            columns[schema] = {(t, c) for t, cols in catalog.items() for c in cols}
    report = splits.leakage_report(assignment, columns, pairs)
    _write_results(out, report)
    typer.echo(
        f"{'PASSED' if report['passed'] else 'FAILED'}: {report['queries']} queries, "
        f"{report['templates']} templates, {report['templates_in_several_splits']} shared"
    )
    if not report["passed"]:
        raise typer.Exit(1)


@load_app.command("fixtures")
def load_fixtures() -> None:
    """Create the small deterministic tables in schema `fixtures` (replaces existing)."""
    from querydatabase.datasets import fixtures

    fixtures.load(Settings.from_env().sandbox_ddl_dsn)
    typer.echo(f"loaded schema {fixtures.SCHEMA}")


def _write_results(path: Path | None, payload: dict[str, Any]) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n")
    typer.echo(f"\nwrote {path}")


@app.command()
def recommend(
    sql_file: SqlOption,
    schema: SchemaOption = "public",
    rules_only: Annotated[
        bool, typer.Option(help="Rule candidates by HypoPG cost only; no models needed.")
    ] = False,
) -> None:
    """Recommend indexes for one query. Builds nothing: picks are not measured here."""
    from querydatabase.pipeline import recommend as run_recommend

    sql = sql_file.read_text()
    with psycopg.connect(Settings.from_env().sandbox_runner_dsn, autocommit=True) as conn:
        if rules_only:
            result = run_recommend(conn, sql, schema)
            typer.echo("HypoPG estimates (planner cost, not measured time):")
            for e in result.estimates:
                mark = "measure" if e.worth_measuring else "skip   "
                typer.echo(f"  {mark} est. cost x{e.cost_ratio:<7.3f} {_describe(e.candidate)}")
            return
        from querydatabase.advisor import Advisor, Config

        advice = Advisor(Config.load()).advise(conn, sql, schema)
    if not advice.picks:
        typer.echo("No index recommended.")
    for i, c in enumerate(advice.picks, 1):
        ratio = next(e.cost_ratio for e in advice.estimates if e.candidate.key == c.key)
        typer.echo(f"{i}. {_describe(c)}  [{c.source}] est. cost x{ratio:.3f} (not measured)")
    stages = ", ".join(f"{k} {v:.1f}s" for k, v in advice.seconds.items())
    typer.echo(f"time: {stages}; peak memory {advice.peak_rss_mb:.0f} MB")
    typer.echo("Run `querydatabase benchmark` to measure before trusting a speedup.")


@app.command()
def latency(
    split: Annotated[str, typer.Option(help="validation or test.")] = "validation",
    limit: Annotated[int, typer.Option(help="How many queries, seeded sample.")] = 50,
    seed: SeedOption = 2026,
    threads: Annotated[int | None, typer.Option(help="CPU threads (default: all).")] = None,
    out: Annotated[Path, typer.Option(help="Results path.")] = Path("results/phase6/latency.json"),
) -> None:
    """Time the whole advisor per query on CPU (run with the machine idle)."""
    import random

    from querydatabase.advisor import CONFIG_PATH, Advisor, Config
    from querydatabase.eval import data

    try:
        records = data.load(split)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    sample = random.Random(seed).sample(records, min(limit, len(records)))
    advisor = Advisor(Config.load(), threads)
    rows = []
    with psycopg.connect(Settings.from_env().sandbox_runner_dsn, autocommit=True) as conn:
        for i, r in enumerate(sample, 1):
            advice = advisor.advise(conn, r["sql"], r["schema"])
            rows.append(
                {
                    "query_id": r["query_id"],
                    "picks": len(advice.picks),
                    "generator_valid": advice.generator_valid,
                    "seconds": advice.seconds,
                    "peak_rss_mb": advice.peak_rss_mb,
                }
            )
            typer.echo(f"[{i}/{len(sample)}] {r['query_id']} {advice.seconds['total']:.1f}s")

    def quantiles(stage: str) -> dict[str, float]:
        values = sorted(row["seconds"][stage] for row in rows)
        return {
            "p50": values[len(values) // 2],
            "p95": values[min(len(values) - 1, int(0.95 * len(values)))],
        }

    summary = {
        "split": split,
        "queries": len(rows),
        "seconds": {stage: quantiles(stage) for stage in rows[0]["seconds"]},
        "peak_rss_mb": max(row["peak_rss_mb"] for row in rows),
        "threads": threads,
        "config": json.loads(CONFIG_PATH.read_text()),
    }
    _write_results(out, {"summary": summary, "queries": rows})
    typer.echo(json.dumps(summary["seconds"]["total"]))


@app.command()
def benchmark(
    sql_file: SqlOption,
    schema: SchemaOption = "public",
    top: Annotated[int, typer.Option(help="How many HypoPG-ranked candidates to measure.")] = 3,
    seed: SeedOption = 0,
    out: OutOption = None,
    noise_path: NoiseOption = NOISE_PROFILE,
) -> None:
    """Build the best candidates in the sandbox and measure them."""
    from querydatabase.benchmark.stats import is_helpful
    from querydatabase.pipeline import benchmark as run_benchmark

    noise_model, profile = _noise(noise_path)
    run = run_benchmark(
        Settings.from_env().sandbox_ddl_dsn,
        sql_file.stem,
        sql_file.read_text(),
        schema,
        top,
        seed,
        noise_model,
    )
    typer.echo(f"environment {run.environment_id}")
    verdicts = []
    for m in run.measurements:
        helpful = m.status == "ok" and is_helpful(m.baseline_ms, m.candidate_ms, m.ci_low or 0.0)
        verdicts.append(helpful)
        result = (
            f"x{m.speedup:.2f} [{m.ci_low:.2f}, {m.ci_high:.2f}]"
            if m.speedup is not None and m.ci_low is not None and m.ci_high is not None
            else m.status
        )
        typer.echo(
            f"  {'HELPFUL' if helpful else 'no     '} measured {result:<24} "
            f"used={m.index_used!s:<5} {m.index_bytes / 1e6:.1f} MB  {_describe(m.candidate)}"
        )
    _write_results(
        out,
        {
            "kind": "benchmark",
            "query_id": sql_file.stem,
            "schema": schema,
            "seed": seed,
            "protocol": _protocol(),
            "noise_profile": profile,
            "environment_id": run.environment_id,
            "environment": run.environment,
            "hypopg_estimates": [
                {
                    "candidate": e.candidate.model_dump(mode="json"),
                    "estimated_cost_ratio": e.cost_ratio,
                    "used_in_plan": e.used,
                }
                for e in run.recommendation.estimates
            ],
            "measurements": [
                m.model_dump(mode="json") | {"helpful": h}
                for m, h in zip(run.measurements, verdicts, strict=True)
            ],
        },
    )


@app.command()
def aa(
    trials: Annotated[int, typer.Option(help="A/A trials per suite query.")] = 20,
    seed: SeedOption = 0,
    out: OutOption = None,
    noise_path: NoiseOption = NOISE_PROFILE,
    sql_file: Annotated[
        Path | None, typer.Option("--sql", help="Run one query instead of the built-in suite.")
    ] = None,
    schema_name: Annotated[str, typer.Option("--schema", help="Schema for --sql.")] = "public",
) -> None:
    """A/A test: build an index the query cannot use and check nothing looks helpful."""
    from querydatabase.pipeline import aa_suite, aa_summary, aa_trials

    settings = Settings.from_env()
    noise_model, profile = _noise(noise_path)
    suite = (
        [(sql_file.stem, schema_name, sql_file.read_text())] if sql_file is not None else aa_suite()
    )
    per_query = []
    everything = []
    for position, (query_id, schema, query) in enumerate(suite):
        env_id, decoy, measurements = aa_trials(
            settings.sandbox_ddl_dsn,
            query_id,
            query,
            schema,
            trials,
            seed + 1000 * position,
            noise_model,
        )
        summary = aa_summary(measurements)
        everything += measurements
        typer.echo(f"{query_id:<22} decoy {_describe(decoy):<40} {summary}")
        per_query.append(
            {
                "query_id": query_id,
                "decoy": decoy.model_dump(mode="json"),
                "environment_id": env_id,
                "summary": summary,
                "measurements": [m.model_dump(mode="json") for m in measurements],
            }
        )
    overall = aa_summary(everything)
    typer.echo(f"\noverall {overall}")
    _write_results(
        out,
        {
            "kind": "aa_test",
            "seed": seed,
            "trials_per_query": trials,
            "protocol": _protocol(),
            "noise_profile": profile,
            "summary": overall,
            "queries": per_query,
        },
    )


@app.command("noise-profile")
def noise_profile(
    source: Annotated[Path, typer.Option("--from", help="A/A results JSON from `aa`.")],
    out: Annotated[Path, typer.Option("--out", help="Where to write the profile.")] = NOISE_PROFILE,
) -> None:
    """Estimate pass-level noise from an A/A run, for use by later benchmarks."""
    from querydatabase.benchmark import noise

    profile = noise.from_aa_results(source)
    typer.echo(
        f"absolute {profile['absolute_ms']:.3f} ms, relative {profile['relative']:.4f} "
        f"from {profile['pass_pairs']} pass pairs"
    )
    _write_results(out, profile)


def _describe(candidate: IndexCandidate) -> str:
    include = f" INCLUDE ({', '.join(candidate.include)})" if candidate.include else ""
    return f"{candidate.table}({', '.join(candidate.columns)}){include}"


def _protocol() -> dict[str, Any]:
    from querydatabase.benchmark import runner, stats

    return {
        "warmup_runs": runner.WARMUP_RUNS,
        "measured_runs": runner.MEASURED_RUNS,
        "max_attempts": runner.MAX_ATTEMPTS,
        "max_baseline_drift": stats.MAX_BASELINE_DRIFT,
        "min_drift_ms": stats.MIN_DRIFT_MS,
        "min_profile_ms": stats.MIN_PROFILE_MS,
        "min_speedup": stats.MIN_SPEEDUP,
        "min_saved_ms": stats.MIN_SAVED_MS,
        "confidence": stats.CONFIDENCE,
        "resamples": stats.RESAMPLES,
    }


@app.command()
def version() -> None:
    """Print the QueryDatabase version."""
    typer.echo(__version__)


def _check_app(dsn: str) -> list[str]:
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        row = conn.execute("SELECT count(*) FROM pg_extension WHERE extname = 'hypopg'").fetchone()
    return (
        ["app database has hypopg installed; it belongs in the sandbox only"]
        if row and row[0]
        else []
    )


def _check_sandbox(dsn: str) -> list[str]:
    problems = []
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        row = conn.execute(
            "SELECT extversion FROM pg_extension WHERE extname = 'hypopg'"
        ).fetchone()
        if row is None:
            problems.append("sandbox is missing the hypopg extension")
        for name, expected in SANDBOX_SETTINGS.items():
            actual = conn.execute("SELECT current_setting(%s)", (name,)).fetchone()
            if actual is None or actual[0] != expected:
                problems.append(f"sandbox {name} is {actual and actual[0]}, expected {expected}")
    return problems


@app.command()
def doctor() -> None:
    """Check that both databases are reachable and the sandbox is configured."""
    settings = Settings.from_env()
    checks: dict[str, Callable[[], list[str]]] = {
        "app database": lambda: _check_app(settings.app_dsn),
        "sandbox (admin)": lambda: _check_sandbox(settings.sandbox_admin_dsn),
        "sandbox (ddl role)": lambda: _check_sandbox(settings.sandbox_ddl_dsn),
        "sandbox (runner role)": lambda: _check_sandbox(settings.sandbox_runner_dsn),
    }
    failed = False
    for name, check in checks.items():
        try:
            problems = check()
        except psycopg.Error as exc:
            problems = [f"cannot connect: {str(exc).strip().splitlines()[0]}"]
        failed = failed or bool(problems)
        typer.echo(f"{'FAIL' if problems else 'ok  '} {name}")
        for problem in problems:
            typer.echo(f"     {problem}")
    if failed:
        typer.echo("Hint: run `make up` to start the databases.")
        raise typer.Exit(1)


@app.command()
def analyze(
    sql_file: Annotated[
        Path | None, typer.Option("--sql", help="File with one SELECT; runs EXPLAIN ANALYZE.")
    ] = None,
    plan_file: Annotated[
        Path | None, typer.Option("--plan", help="Saved EXPLAIN (FORMAT JSON) output; offline.")
    ] = None,
    schema: Annotated[str, typer.Option(help="Schema the query runs against.")] = "public",
    as_json: Annotated[bool, typer.Option("--json", help="Print the Analysis as JSON.")] = False,
) -> None:
    """Find plan problems in a query (--sql) or a saved plan (--plan)."""
    from querydatabase.analyzer.analyze import analyze_plan, analyze_sql
    from querydatabase.analyzer.sql import SqlError

    if (sql_file is None) == (plan_file is None):
        typer.echo("Pass exactly one of --sql and --plan.", err=True)
        raise typer.Exit(2)
    try:
        if sql_file is not None:
            settings = Settings.from_env()
            result = analyze_sql(settings.sandbox_runner_dsn, sql_file.read_text(), schema)
        else:
            assert plan_file is not None
            result = analyze_plan(plan_file.read_text())
    except (SqlError, ValueError, psycopg.Error) as exc:
        typer.echo(f"error: {str(exc).strip().splitlines()[0]}", err=True)
        raise typer.Exit(1) from exc

    if as_json:
        typer.echo(result.model_dump_json(indent=2))
    else:
        _print_analysis(result)


def _print_analysis(result: Analysis) -> None:
    plan = result.plan
    if result.timed_out:
        typer.echo("EXPLAIN ANALYZE hit the statement timeout; showing the plain plan.")
    elif plan.analyzed:
        typer.echo(f"Execution: {plan.execution_ms:.1f} ms (EXPLAIN ANALYZE)")
    else:
        typer.echo("Plain EXPLAIN plan: no timings, so no findings.")

    nodes = {node.node_id: node for node in plan.root.walk()}
    typer.echo(f"\nFindings ({len(result.findings)}):")
    for finding in result.findings:
        node = nodes[finding.node_id]
        target = node.relation or node.node_type
        typer.echo(
            f"  {finding.kind:<19} {finding.severity:>5.0%}  node {node.node_id:<8} {target}"
        )

    if result.features is not None:
        typer.echo("\nColumn usage:")
        for table in result.features.tables:
            roles = {
                "eq": table.equality,
                "range": table.range,
                "join": table.join,
                "group": table.group_by,
                "order": table.order_by,
            }
            used = "  ".join(f"{k}={','.join(v)}" for k, v in roles.items() if v)
            typer.echo(f"  {table.schema_name}.{table.table:<12} {used}")


@generator_app.command("export")
def generator_export(
    out_dir: Annotated[Path, typer.Option(help="Where the chat JSONL files go.")] = DATA_DIR
    / "sft",
    out: OutOption = Path("results/phase5/sft_data.json"),
) -> None:
    """Write train and validation chat examples for fine-tuning (upload out_dir to Kaggle)."""
    from querydatabase.eval import data
    from querydatabase.generator import dataset

    summary: dict[str, Any] = {
        "model_id": dataset.MODEL_ID,
        "model_revision": dataset.MODEL_REVISION,
    }
    for split in ("train", "validation"):
        records = data.load(split)
        tables = {
            s: json.loads((DATA_DIR / "labels" / f"{s}.tables.json").read_text())
            for s in {r["schema"] for r in records}
        }
        examples = [dataset.example(r, tables[r["schema"]]) for r in records]
        counts = dataset.token_counts(examples, RAW_DIR)
        dataset.write(examples, out_dir / f"{split}.jsonl")
        empty = sum(e["messages"][-1]["content"] == '{"indexes": []}' for e in examples)
        summary[split] = dataset.length_summary(counts) | {
            "empty_target_share": empty / len(examples)
        }
        typer.echo(f"{split}: {len(examples)} examples -> {out_dir / f'{split}.jsonl'}")
    _write_results(out, summary)
    typer.echo(json.dumps(summary, indent=2))


@generator_app.command("predict")
def generator_predict(
    model: Annotated[Path, typer.Option(help="GGUF model file.")],
    name: Annotated[str, typer.Option(help="Short name, e.g. base_q4 or finetuned_q4.")],
    split: Annotated[str, typer.Option(help="validation or test.")] = ("validation"),
    limit: Annotated[int | None, typer.Option(help="Stop after this many queries.")] = None,
    threads: Annotated[int | None, typer.Option(help="CPU threads (default: all).")] = None,
    seed: SeedOption = 2026,
) -> None:
    """Run the generator on CPU over a split (resumable); writes data/eval/<split>_<name>.jsonl."""
    from querydatabase.eval import data, report
    from querydatabase.generator import infer

    try:
        records = data.load(split)[:limit]
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    tables = {
        s: json.loads((DATA_DIR / "labels" / f"{s}.tables.json").read_text())
        for s in {r["schema"] for r in records}
    }
    out = report.generator_path(split, name)
    generator = infer.Generator(model, seed, threads)
    for i, line in enumerate(infer.predict(generator, records, tables, out), 1):
        picks = ", ".join(f"{c['table']}({','.join(c['columns'])})" for c in line["candidates"])
        mark = "ok " if line["valid"] else "BAD"
        typer.echo(f"[{i}] {line['query_id']} {mark} {line['seconds']:5.1f}s  {picks or '-'}")


@generator_app.command("estimate")
def generator_estimate(
    name: Annotated[str, typer.Option(help="Generator name used with `generator predict`.")],
    split: Annotated[str, typer.Option(help="validation or test.")] = ("validation"),
) -> None:
    """HypoPG estimates (EXPLAIN only) for the generator's new candidates, for the ranker."""
    from querydatabase.datagen import label as labeller
    from querydatabase.eval import data, report
    from querydatabase.generator import estimates

    try:
        records = data.load(split)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    predictions = {
        r["query_id"]: r for r in labeller.read_records(report.generator_path(split, name))
    }
    out = report.estimates_path(split, name)
    runner_dsn = Settings.from_env().sandbox_runner_dsn
    for i, line in enumerate(estimates.estimate_new(runner_dsn, records, predictions, out), 1):
        typer.echo(f"[{i}] {line['query_id']} {len(line['entries'])} new candidates")


@app.command(name="eval")
def evaluate(
    split: Annotated[str, typer.Option(help="validation or test.")] = ("validation"),
    dexter: Annotated[
        bool, typer.Option(help="First collect Dexter suggestions (Docker, resumable).")
    ] = False,
    measure_missing: Annotated[
        bool,
        typer.Option(help="Measure picks labelling never measured, then rebuild (resumable)."),
    ] = False,
    seed: SeedOption = 2026,
    noise_path: NoiseOption = NOISE_PROFILE,
    out: OutOption = None,
) -> None:
    """Tune on train, score every method on a split, write results/phase4/<split>_report.json."""
    from querydatabase.eval import data, extra, report
    from querydatabase.eval import dexter as dexter_run

    try:
        records = data.load(split)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    out = out or Path(f"results/phase4/{split}_report.json")
    settings = Settings.from_env()

    if dexter:
        path = report.dexter_path(split)
        todo = len(records) - len(_done_ids(path))
        for i, result in enumerate(dexter_run.run(settings.sandbox_runner_dsn, records, path), 1):
            found = len(result["indexes"])
            typer.echo(f"dexter [{i}/{todo}] {result['query_id']} {result['status']} {found}")

    typer.echo("tuning on train and scoring ...")
    result = report.build(split, seed)
    if measure_missing:
        picks = extra.load_picks(report.picks_path(split))
        todo_picks = extra.missing(records, picks, report.extra_path(split))
        total = sum(len(v) for v in todo_picks.values())
        typer.echo(f"measuring {total} picks over {len(todo_picks)} queries")
        noise_model, _ = _noise(noise_path)
        started, count = time.monotonic(), 0
        for query_id, lines in extra.measure_missing(
            settings.sandbox_ddl_dsn,
            records,
            todo_picks,
            report.extra_path(split),
            noise_model,
            data.LABELS_DIR,
        ):
            count += len(lines)
            eta = (time.monotonic() - started) / count * (total - count) / 60
            typer.echo(f"[{count}/{total}] {query_id}  eta {eta:.0f} min")
        result = report.build(split, seed)

    _write_results(out, result)
    for name, summary in result["methods"].items():
        s = summary["all"]
        row = "  ".join(
            f"{metric}={s[metric]['value']:.3f}"
            for metric in ("hit_at_1", "hit_at_3", "regret", "false_positive_rate")
            if s[metric]["value"] is not None
        )
        typer.echo(f"{name:<22} {row}  unknown={s['unknown_picks']}")


def _done_ids(path: Path) -> set[str]:
    from querydatabase.datagen import label as labeller

    return {r["query_id"] for r in labeller.read_records(path) if r["status"] == "ok"}


CALIBRATION = Path("results/phase6/calibration.json")


@optimize_app.command("calibrate")
def optimize_calibrate(
    out: Annotated[Path, typer.Option(help="Results path.")] = CALIBRATION,
) -> None:
    """Fit HypoPG cost ratio -> measured time ratio on train; check it on validation."""
    from querydatabase.eval import data
    from querydatabase.optimizer import costs

    fit = costs.fit_exponent(costs.calibration_pairs(data.load("train")))
    check = costs.check(costs.calibration_pairs(data.load("validation")), fit["exponent"])
    _write_results(out, {"train": fit, "validation": check})
    typer.echo(f"exponent {fit['exponent']:.3f} from {fit['pairs']} train measurements")


@optimize_app.command("run")
def optimize_run(
    split: Annotated[str, typer.Option(help="validation or test.")] = "validation",
    schema: Annotated[
        list[str] | None, typer.Option(help="Schemas to run (default: the split's).")
    ] = None,
    seed: SeedOption = 2026,
) -> None:
    """Workload experiment per schema: write cost, solve, replay (benchmark: run alone)."""
    from querydatabase.eval import data
    from querydatabase.optimizer import run

    try:
        names = schema or [s for s in data.schemas(split) if s not in run.SKIPPED_SCHEMAS]
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    exponent = json.loads(CALIBRATION.read_text())["train"]["exponent"]
    settings = Settings.from_env()
    for name in names:
        run.run(
            settings.sandbox_ddl_dsn,
            settings.sandbox_runner_dsn,
            split,
            name,
            exponent,
            seed,
            log=typer.echo,
        )


@optimize_app.command("report")
def optimize_report(
    split: Annotated[str, typer.Option(help="validation or test.")] = "validation",
    seed: SeedOption = 2026,
    noise_path: NoiseOption = NOISE_PROFILE,
    out: OutOption = None,
) -> None:
    """Predicted and measured workload gains from finished experiments."""
    from querydatabase.eval import data
    from querydatabase.optimizer import run

    try:
        names = [s for s in data.schemas(split) if s not in run.SKIPPED_SCHEMAS]
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    noise_model, _ = _noise(noise_path)
    states = [run.load_state(run.state_path(split, n)) for n in names]
    summary = run.summarize([s for s in states if s], noise_model, seed)
    summary["calibration"] = json.loads(CALIBRATION.read_text())
    _write_results(out or Path(f"results/phase6/{split}_workloads.json"), summary)
    for name, m in summary["methods"].items():
        typer.echo(
            f"{name:<24} net {m['measured_net_ms_total']:9.1f} ms  verified gain "
            f"{m['verified_gain']}/{m['instances']}  verified loss {m['verified_loss']}"
        )
    g = summary["greedy_vs_exact"]
    typer.echo(f"greedy = exact on {g['same_set']}/{g['instances']} instances")


WEB_DATA = Path("web/public/data")
WEB_SCHEMA = Path("web/src/data/schema.json")


@export_app.command("web")
def export_web(
    split: Annotated[str, typer.Option(help="The split whose results the site shows.")] = "test",
    out: Annotated[Path, typer.Option(help="Site data directory.")] = WEB_DATA,
    seed: SeedOption = 2026,
) -> None:
    """Write the site's JSON from stored measurements and results (HypoPG only, no benchmark)."""
    from querydatabase.export import write

    try:
        write.write(out, split, seed, Settings.from_env().sandbox_runner_dsn, log=typer.echo)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


@export_app.command("schema")
def export_schema(
    out: Annotated[Path, typer.Option(help="JSON schema path.")] = WEB_SCHEMA,
) -> None:
    """JSON schema of the exported data, for the web app's generated TypeScript types."""
    from querydatabase.export import write

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(write.schema())
    typer.echo(f"wrote {out}")


@app.command()
def serve(
    host: Annotated[str, typer.Option(help="Interface to bind.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port.")] = 8000,
) -> None:
    """Run the API. Settings: QD_MODE (public or local) and others in .env.example."""
    import uvicorn

    uvicorn.run("querydatabase.api.main:app_from_env", factory=True, host=host, port=port)


@app.command()
def worker(
    once: Annotated[bool, typer.Option(help="Exit when the queue is empty.")] = False,
    data_dir: Annotated[Path, typer.Option(help="Site data directory.")] = WEB_DATA,
    seed: SeedOption = 2026,
) -> None:
    """Run queued benchmark jobs one at a time (local mode; benchmark: keep the machine idle)."""
    from querydatabase.api.store import Store
    from querydatabase.worker.main import work

    work(Settings.from_env(), Store.load(data_dir), seed, once=once, log=typer.echo)


if __name__ == "__main__":
    app()
