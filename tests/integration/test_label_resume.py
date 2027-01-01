"""Kill the labeller mid-run, resume, and check nothing is duplicated or lost."""

import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import psycopg

from querydatabase.config import Settings
from querydatabase.datagen import queries
from querydatabase.datagen.label import read_records
from querydatabase.datagen.schemas import generate
from querydatabase.datasets import synthetic

# Most queries take over 5 ms at this scale, so they are labelled, not skipped, and the
# labeller is still running when it is killed. Own schema name: syn_crm is untouched.
SCHEMA = replace(generate("crm", 2026, scale=0.3), name="it_crm")
COUNT = 6


def run_labeller(workdir: Path) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "querydatabase.cli",
            "label",
            "--schema",
            SCHEMA.name,
            "--noise",
            "missing.json",
        ],
        cwd=workdir,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def test_kill_and_resume(settings: Settings, tmp_path: Path) -> None:
    synthetic.load(settings.sandbox_ddl_dsn, SCHEMA)
    with psycopg.connect(settings.sandbox_runner_dsn, autocommit=True) as conn:
        workload = queries.generate(conn, SCHEMA.name, COUNT, seed=11)
    queries.save(workload, tmp_path / "data" / "queries" / f"{SCHEMA.name}.jsonl")
    manifest = json.loads(Path("data/splits.manifest.json").read_text())
    manifest["splits"][SCHEMA.name] = "train"
    (tmp_path / "data" / "splits.manifest.json").write_text(json.dumps(manifest))
    labels = tmp_path / "data" / "labels" / f"{SCHEMA.name}.jsonl"

    child = run_labeller(tmp_path)
    deadline = time.monotonic() + 300
    while len(read_records(labels)) < 2:
        assert child.poll() is None, child.stdout.read() if child.stdout else ""
        assert time.monotonic() < deadline, "labeller made no progress"
        time.sleep(0.2)
    assert child.poll() is None, "labeller finished before it could be interrupted"
    os.kill(child.pid, signal.SIGKILL)
    child.wait(timeout=10)
    before = [r["query_id"] for r in read_records(labels)]
    assert 2 <= len(before) < COUNT

    resumed = run_labeller(tmp_path)
    output, _ = resumed.communicate(timeout=600)
    assert resumed.returncode == 0, output
    ids = [r["query_id"] for r in read_records(labels)]
    assert len(ids) == len(set(ids)) == COUNT
    assert ids[: len(before)] == before  # earlier records untouched
    assert sorted(ids) == sorted(q.query_id for q in workload)
