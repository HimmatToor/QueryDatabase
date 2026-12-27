"""Protocol logic with scripted timings: shared baselines, drift retries, timeouts."""

from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from querydatabase.benchmark import runner
from querydatabase.contracts import IndexCandidate

A = IndexCandidate(table="t", columns=("a",), source="rule")
B = IndexCandidate(table="t", columns=("b",), source="rule")


def timings(ms: float) -> tuple[float, ...]:
    return tuple(ms + 0.1 * i for i in range(runner.MEASURED_RUNS))


def script(
    monkeypatch: pytest.MonkeyPatch,
    baselines: list[tuple[float, ...] | None],
    candidates: list[runner._CandidateRun | Exception],
) -> list[str]:
    """Replace the database passes with scripted results; returns the call order."""
    calls: list[str] = []
    base_iter: Iterator[tuple[float, ...] | None] = iter(baselines)
    cand_iter = iter(candidates)

    def baseline(conn: Any, query: str) -> tuple[float, ...] | None:
        calls.append("B")
        return next(base_iter)

    def candidate(conn: Any, query: str, c: IndexCandidate) -> runner._CandidateRun:
        calls.append("C" + c.columns[0])
        result = next(cand_iter)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(runner, "_baseline", baseline)
    monkeypatch.setattr(runner, "_candidate", candidate)
    return calls


def run(candidate_ms: float | None) -> runner._CandidateRun:
    return runner._CandidateRun(
        None if candidate_ms is None else timings(candidate_ms), True, 8192, 5.0
    )


def measure(candidates: list[IndexCandidate]) -> list[Any]:
    return runner.measure(None, "q", "SELECT 1", candidates, "env", seed=1)  # type: ignore[arg-type]


def test_baselines_are_shared_between_candidates(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = script(monkeypatch, [timings(100), timings(101), timings(100)], [run(50), run(99)])
    a, b = measure([A, B])
    assert calls == ["B", "Ca", "B", "Cb", "B"]
    assert a.status == "ok" and a.speedup == pytest.approx(2.0, rel=0.05)
    assert len(a.baseline_ms) == 2 * runner.MEASURED_RUNS
    assert b.status == "ok" and b.ci_low is not None


def test_drift_retries_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    # 100 -> 130 drifts; the retry is compared with 130 -> 128.
    calls = script(monkeypatch, [timings(100), timings(130), timings(128)], [run(60), run(60)])
    [m] = measure([A])
    assert calls == ["B", "Ca", "B", "Ca", "B"]
    assert m.status == "ok" and m.attempts == 2
    assert min(m.baseline_ms) >= 128


def test_persistent_drift_is_unstable(monkeypatch: pytest.MonkeyPatch) -> None:
    script(
        monkeypatch,
        [timings(100), timings(130), timings(170), timings(220)],
        [run(60), run(60), run(60)],
    )
    [m] = measure([A])
    assert m.status == "unstable" and m.attempts == runner.MAX_ATTEMPTS
    assert m.speedup is None


def test_candidate_timeout_is_censored(monkeypatch: pytest.MonkeyPatch) -> None:
    script(monkeypatch, [timings(100), timings(100)], [run(None)])
    [m] = measure([A])
    assert m.status == "candidate_timeout"
    assert m.candidate_ms == () and m.speedup is None


def test_baseline_timeout_skips_all_candidates(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = script(monkeypatch, [None], [])
    assert [m.status for m in measure([A, B])] == ["baseline_timeout"] * 2
    assert calls == ["B"]


def test_build_failure_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    script(monkeypatch, [timings(100), timings(100)], [psycopg.Error("boom"), run(50)])
    a, b = measure([A, B])
    assert a.status == "build_failed"
    assert b.status == "ok"
