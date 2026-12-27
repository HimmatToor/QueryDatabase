"""Detectors on captured plans (scripts/capture_plan_fixtures.py). No database needed."""

import json
from pathlib import Path
from typing import Any

import pytest

from querydatabase.analyzer.detectors import detect
from querydatabase.analyzer.plan import parse_plan

FIXTURES = sorted((Path(__file__).parents[1] / "fixtures" / "plans").glob("*.json"))


def test_enough_fixtures() -> None:
    assert len(FIXTURES) >= 20


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.stem)
def test_findings_match_expected(path: Path) -> None:
    fixture: dict[str, Any] = json.loads(path.read_text())
    plan = parse_plan(fixture["explain"])
    nodes = {node.node_id: node for node in plan.root.walk()}

    found = sorted(
        (f.kind, nodes[f.node_id].node_type, nodes[f.node_id].relation) for f in detect(plan)
    )
    expected = sorted((e["kind"], e["node_type"], e["relation"]) for e in fixture["expected"])
    assert found == expected, fixture["description"]
