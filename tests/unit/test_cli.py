import pytest
from typer.testing import CliRunner

from querypilot import __version__
from querypilot.cli import app
from querypilot.config import Settings

runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert result.output.strip() == __version__


@pytest.mark.parametrize("command", ["analyze", "eval"])
def test_placeholders_exit_nonzero(command: str) -> None:
    assert runner.invoke(app, [command]).exit_code == 2


def test_settings_read_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SANDBOX_DB_PORT", "6000")
    monkeypatch.setenv("QP_RUNNER_PASSWORD", "secret")
    dsn = Settings.from_env().sandbox_runner_dsn
    assert "port=6000" in dsn
    assert "user=qp_runner" in dsn
    assert "password=secret" in dsn
