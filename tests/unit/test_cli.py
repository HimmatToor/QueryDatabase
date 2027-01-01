import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from querydatabase import __version__
from querydatabase.cli import app
from querydatabase.config import Settings
from querydatabase.contracts import Analysis
from querydatabase.eval import data

runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert result.output.strip() == __version__


def test_eval_refuses_the_sealed_test_split(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(data, "TEST_SPLIT_OPEN", False)
    result = runner.invoke(app, ["eval", "--split", "test"])
    assert result.exit_code == 2 and "sealed" in result.output


FIXTURE = Path(__file__).parents[1] / "fixtures" / "plans" / "seq_scan_selective.json"


def plan_file(tmp_path: Path) -> Path:
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(json.loads(FIXTURE.read_text())["explain"]))
    return path


def test_analyze_saved_plan(tmp_path: Path) -> None:
    result = runner.invoke(app, ["analyze", "--plan", str(plan_file(tmp_path))])
    assert result.exit_code == 0, result.output
    assert "seq_scan" in result.output
    assert "orders" in result.output


def test_analyze_saved_plan_json(tmp_path: Path) -> None:
    result = runner.invoke(app, ["analyze", "--plan", str(plan_file(tmp_path)), "--json"])
    analysis = Analysis.model_validate_json(result.output)
    assert [f.kind for f in analysis.findings] == ["seq_scan"]
    assert analysis.features is None


@pytest.mark.parametrize("args", [[], ["--sql", "a.sql", "--plan", "b.json"]])
def test_analyze_needs_exactly_one_input(args: list[str]) -> None:
    assert runner.invoke(app, ["analyze", *args]).exit_code == 2


def test_analyze_rejects_bad_plan(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    result = runner.invoke(app, ["analyze", "--plan", str(bad)])
    assert result.exit_code == 1
    assert "error:" in result.output


def test_settings_read_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SANDBOX_DB_PORT", "6000")
    monkeypatch.setenv("QP_RUNNER_PASSWORD", "secret")
    dsn = Settings.from_env().sandbox_runner_dsn
    assert "port=6000" in dsn
    assert "user=qp_runner" in dsn
    assert "password=secret" in dsn
