"""`querydatabase analyze` on all 22 TPC-H queries against the live sandbox (make load-tpch)."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from querydatabase.cli import app
from querydatabase.contracts import Analysis
from querydatabase.datasets import tpch


@pytest.mark.parametrize("query_id", sorted(tpch.queries()))
def test_analyze_cli_handles_query(query_id: str, tmp_path: Path) -> None:
    path = tmp_path / f"{query_id}.sql"
    path.write_text(tpch.queries()[query_id])
    result = CliRunner().invoke(
        app, ["analyze", "--sql", str(path), "--schema", tpch.SCHEMA, "--json"]
    )
    assert result.exit_code == 0, result.output
    analysis = Analysis.model_validate_json(result.output)
    assert analysis.features is not None
    assert analysis.plan.analyzed != analysis.timed_out
