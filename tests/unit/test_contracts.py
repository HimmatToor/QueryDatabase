from typing import Any

import pytest
from pydantic import ValidationError

from querydatabase.contracts import IndexCandidate, Measurement, PlanFinding, WorkloadItem


def candidate(**overrides: Any) -> IndexCandidate:
    fields: dict[str, Any] = {"table": "orders", "columns": ["customer_id"], "source": "rule"}
    return IndexCandidate.model_validate(fields | overrides)


def measurement(**overrides: Any) -> Measurement:
    fields: dict[str, Any] = {
        "query_id": "q1",
        "candidate": candidate(),
        "status": "ok",
        "baseline_ms": [100.0, 101.0],
        "candidate_ms": [40.0, 41.0],
        "speedup": 2.5,
        "ci_low": 2.3,
        "ci_high": 2.6,
        "index_used": True,
        "index_bytes": 8192,
        "build_ms": 12.0,
        "attempts": 1,
        "environment_id": "env",
    }
    return Measurement.model_validate(fields | overrides)


class TestIndexCandidate:
    def test_valid_composite_with_include(self) -> None:
        c = candidate(columns=["customer_id", "order_date"], include=["total"])
        assert c.columns == ("customer_id", "order_date")
        assert c.schema_name == "public"

    @pytest.mark.parametrize(
        "overrides",
        [
            {"columns": []},
            {"columns": ["a", "b", "c", "d", "e"]},
            {"columns": ["a", "a"]},
            {"columns": ["a"], "include": ["a"]},
            {"include": ["b", "b"]},
            {"table": "Orders"},
            {"table": "orders; drop table x"},
            {"columns": ['a"b']},
            {"table": "x" * 64},
            {"source": "human"},
            {"method": "hash"},
        ],
    )
    def test_rejects_invalid(self, overrides: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            candidate(**overrides)

    def test_key_ignores_source_and_include_order(self) -> None:
        a = candidate(include=["x", "y"], source="rule")
        b = candidate(include=["y", "x"], source="llm")
        assert a.key == b.key

    def test_key_respects_column_order(self) -> None:
        a = candidate(columns=["a", "b"])
        b = candidate(columns=["b", "a"])
        assert a.key != b.key

    def test_frozen_and_hashable(self) -> None:
        c = candidate()
        assert len({c, candidate()}) == 1
        with pytest.raises(ValidationError):
            c.table = "other"  # type: ignore[misc]

    def test_json_round_trip(self) -> None:
        c = candidate(columns=["a", "b"], include=["c"])
        assert IndexCandidate.model_validate_json(c.model_dump_json()) == c


class TestPlanFinding:
    def test_valid(self) -> None:
        f = PlanFinding(kind="seq_scan", node_id="0.1", severity=0.8, evidence={"rows": 10})
        assert f.severity == 0.8

    @pytest.mark.parametrize("overrides", [{"severity": 1.5}, {"node_id": "root"}])
    def test_rejects_invalid(self, overrides: dict[str, Any]) -> None:
        fields: dict[str, Any] = {"kind": "seq_scan", "node_id": "0", "severity": 0.5}
        with pytest.raises(ValidationError):
            PlanFinding.model_validate(fields | {"evidence": {}} | overrides)


class TestMeasurement:
    def test_valid_ok(self) -> None:
        assert measurement().speedup == 2.5

    def test_timeout_has_no_speedup(self) -> None:
        m = measurement(
            status="candidate_timeout", candidate_ms=[], speedup=None, ci_low=None, ci_high=None
        )
        assert m.speedup is None

    @pytest.mark.parametrize(
        "overrides",
        [
            {"speedup": None},
            {"ci_low": 3.0, "ci_high": 2.0},
            {"ci_low": 0.0},
            {"candidate_ms": []},
            {"baseline_ms": [100.0, -1.0]},
            {"status": "unstable"},
            {"attempts": 0},
            {"index_bytes": -1},
        ],
    )
    def test_rejects_invalid(self, overrides: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            measurement(**overrides)


class TestWorkloadItem:
    def test_query_id_reference(self) -> None:
        assert WorkloadItem(query_id="q1", kind="read", weight=1.0).sql is None

    def test_sql_reference(self) -> None:
        assert WorkloadItem(sql="select 1", kind="read", weight=1.0).query_id is None

    @pytest.mark.parametrize(
        "fields",
        [
            {"kind": "read", "weight": 1.0},
            {"query_id": "q1", "sql": "select 1", "kind": "read", "weight": 1.0},
            {"query_id": "q1", "kind": "read", "weight": 0.0},
        ],
    )
    def test_rejects_invalid(self, fields: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            WorkloadItem.model_validate(fields)
