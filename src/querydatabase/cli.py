"""Command-line entry point: `querydatabase <command>`."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import psycopg
import typer

from querydatabase import __version__
from querydatabase.config import SANDBOX_SETTINGS, Settings
from querydatabase.contracts import Analysis

app = typer.Typer(no_args_is_help=True, add_completion=False, help="PostgreSQL index advisor.")
load_app = typer.Typer(no_args_is_help=True, help="Load benchmark datasets into the sandbox.")
app.add_typer(load_app, name="load")

DATA_DIR = Path("data")


@app.callback()
def main() -> None:
    """QueryDatabase: models propose, Postgres decides."""


@load_app.command("tpch")
def load_tpch(
    sf: Annotated[float, typer.Option(help="TPC-H scale factor (1 is about 1 GB).")] = 0.1,
) -> None:
    """Generate TPC-H locally and load it into schema `tpch` (replaces existing data)."""
    from querydatabase.datasets import tpch

    counts = tpch.load(Settings.from_env().sandbox_ddl_dsn, sf, manifest_dir=DATA_DIR)
    for table, rows in counts.items():
        typer.echo(f"{table:<10} {rows:>10,}")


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


@app.command(name="eval")
def evaluate() -> None:
    """Run the evaluation and write results/ (phase 4)."""
    typer.echo("eval is not implemented yet (phase 4)", err=True)
    raise typer.Exit(2)
