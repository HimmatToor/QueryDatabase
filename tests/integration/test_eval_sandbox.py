"""Dexter and extra measurements against the sandbox's fixtures schema."""

import shutil
import subprocess
from pathlib import Path

import psycopg
import pytest

from querydatabase.benchmark import sandbox
from querydatabase.config import Settings
from querydatabase.contracts import IndexCandidate
from querydatabase.datagen.label import read_records
from querydatabase.eval import dexter, extra

SQL = "SELECT count(*) FROM orders WHERE customer_id = 42"


def image_present() -> bool:
    if shutil.which("docker") is None:
        return False
    found = subprocess.run(["docker", "image", "inspect", dexter.IMAGE], capture_output=True)
    return found.returncode == 0


@pytest.mark.skipif(not image_present(), reason="Dexter image not pulled")
def test_dexter_suggests_the_obvious_index(settings: Settings) -> None:
    result = dexter.suggest(settings.sandbox_runner_dsn, "fixtures", "f-1", SQL)
    assert result["status"] == "ok"
    assert [(i["table"], i["columns"]) for i in result["indexes"]] == [("orders", ["customer_id"])]


def record(environment_id: str) -> dict[str, object]:
    return {
        "query_id": "f-1",
        "schema": "fixtures",
        "sql": SQL,
        "seed": 7,
        "environment_id": environment_id,
        "measurements": [],
    }


def test_missing_picks_are_measured_and_appended(settings: Settings, tmp_path: Path) -> None:
    with psycopg.connect(settings.sandbox_ddl_dsn, autocommit=True) as conn:
        conn.execute("SET search_path = fixtures")
        env_id = sandbox.environment_id(sandbox.environment(conn, "fixtures"))
    pick = IndexCandidate(
        schema_name="fixtures", table="orders", columns=("customer_id",), source="rule"
    )
    out = tmp_path / "extra.jsonl"
    labels = tmp_path / "labels"
    labels.mkdir()
    (labels / "fixtures.tables.json").write_text("{}")  # no estimates: compare as they are
    done = list(
        extra.measure_missing(
            settings.sandbox_ddl_dsn, [record(env_id)], {"f-1": [pick]}, out, None, labels
        )
    )
    assert [q for q, _ in done] == ["f-1"]
    (line,) = read_records(out)
    assert line["status"] == "ok" and line["speedup"] > 1.2

    with pytest.raises(extra.EnvironmentChanged):
        list(
            extra.measure_missing(
                settings.sandbox_ddl_dsn, [record("other")], {"f-1": [pick]}, out, None, labels
            )
        )
