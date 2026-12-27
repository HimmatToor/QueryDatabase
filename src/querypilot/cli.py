"""Command-line entry point: `querypilot <command>`."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import psycopg
import typer

from querypilot import __version__
from querypilot.config import SANDBOX_SETTINGS, Settings

app = typer.Typer(no_args_is_help=True, add_completion=False, help="PostgreSQL index advisor.")
load_app = typer.Typer(no_args_is_help=True, help="Load benchmark datasets into the sandbox.")
app.add_typer(load_app, name="load")

DATA_DIR = Path("data")


@app.callback()
def main() -> None:
    """QueryPilot: models propose, Postgres decides."""


@load_app.command("tpch")
def load_tpch(
    sf: Annotated[float, typer.Option(help="TPC-H scale factor (1 is about 1 GB).")] = 0.1,
) -> None:
    """Generate TPC-H locally and load it into schema `tpch` (replaces existing data)."""
    from querypilot.datasets import tpch

    counts = tpch.load(Settings.from_env().sandbox_ddl_dsn, sf, manifest_dir=DATA_DIR)
    for table, rows in counts.items():
        typer.echo(f"{table:<10} {rows:>10,}")


@app.command()
def version() -> None:
    """Print the QueryPilot version."""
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
def analyze() -> None:
    """Analyze a query and its plan (phase 1)."""
    typer.echo("analyze is not implemented yet (phase 1)", err=True)
    raise typer.Exit(2)


@app.command(name="eval")
def evaluate() -> None:
    """Run the evaluation and write results/ (phase 4)."""
    typer.echo("eval is not implemented yet (phase 4)", err=True)
    raise typer.Exit(2)
