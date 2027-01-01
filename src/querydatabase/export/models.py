"""Shapes of the exported JSON. The API returns the same models, and the web app's
TypeScript types are generated from their JSON schema (`querydatabase export schema`)."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from querydatabase.contracts import AnalyzedPlan, IndexCandidate, PlanFinding

Dataset = Literal["synthetic", "job", "stackexchange"]
Verdict = Literal["hit", "miss", "no_index_needed", "false_positive"]


class _View(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class TableView(_View):
    name: str
    rows: float
    columns: int


class DatabaseView(_View):
    id: str  # the schema name
    name: str
    dataset: Dataset
    description: str
    attribution: str | None
    tables: list[TableView]
    queries: list[str]  # featured query ids, in display order


class Measured(_View):
    """A measured single-index benchmark: medians, and the runs behind them."""

    status: str
    baseline_ms: float | None
    candidate_ms: float | None
    speedup: float | None
    ci95: tuple[float, float] | None
    helpful: bool
    index_used: bool
    index_bytes: int
    build_ms: float
    baseline_runs: list[float]
    candidate_runs: list[float]


class CandidateView(_View):
    index: IndexCandidate
    ddl: str  # display only, rendered from `index`
    origin: Literal["rule", "random", "llm"]
    proposed_by_llm: bool
    estimated_cost_ratio: float | None  # HypoPG estimate, not a measurement
    used_in_hypothetical_plan: bool | None
    ranker_score: float | None
    recommended_rank: int | None  # 1-based position in the advisor's picks
    measured: Measured | None


class QueryView(_View):
    id: str
    database_id: str
    sql: str
    shape: str
    plan: AnalyzedPlan
    findings: list[PlanFinding]
    candidates: list[CandidateView]  # the advisor's picks first, then by ranker score
    llm_output: list[IndexCandidate]  # the fine-tuned generator's answer
    ranker_threshold: float
    improvable: bool  # some measured index is helpful
    best_speedup: float | None  # best helpful measured speedup
    verdict: Verdict


class QuerySet(_View):
    database_id: str
    queries: list[QueryView]


class WorkloadItemView(_View):
    id: str
    kind: Literal["read", "write"]
    sql: str
    table: str | None  # writes only
    baseline_ms: float  # median of the measured baseline pass


class WorkloadIndex(_View):
    index: IndexCandidate
    ddl: str
    bytes: int  # measured size when built in the sandbox


class GridPoint(_View):
    """Greedy's choice at one read share and storage budget: predicted, not measured."""

    read_share: float
    budget_bytes: int | None
    set: list[int]
    bytes: int
    predicted_net_ms: float
    predicted_read_saved_ms: float
    predicted_write_added_ms: float


class ReplayPoint(_View):
    """One optimizer instance from results/phase6/*_workloads.json, measured by replay."""

    mix: str
    read_share: float
    budget: str
    budget_bytes: int | None
    method: str
    set: list[int]
    predicted_net_ms: float
    measured_net_ms: float
    measured_ci95: tuple[float, float]


class WorkloadView(_View):
    database_id: str
    split: str
    reads: list[WorkloadItemView]
    writes: list[WorkloadItemView]
    indexes: list[WorkloadIndex]
    read_shares: list[float]
    budgets: list[int | None]
    grid: list[GridPoint]
    measured: list[ReplayPoint]


class Results(_View):
    """The evaluation, trimmed from results/phase6 files (see `sources`)."""

    commit: str
    sources: list[str]
    data: dict[str, Any]
