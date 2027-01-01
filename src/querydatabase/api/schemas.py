"""Request and response bodies. Requests name databases, queries and workload items by
ID only: unknown fields are rejected, so SQL text cannot reach the server (SPEC 11)."""

from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from querydatabase.contracts import AnalyzedPlan, IndexCandidate, PlanFinding, WorkloadItem
from querydatabase.export.models import Measured

Source = Literal["precomputed", "live"]


class _Body(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Health(_Body):
    status: Literal["ok"]
    mode: Literal["public", "local"]
    sandbox: bool  # the sandbox database answers
    live_inference: bool
    benchmarks: bool


class QueryRef(_Body):
    database_id: str = Field(min_length=1, max_length=64)
    query_id: str = Field(min_length=1, max_length=64)


class AnalyzeResponse(_Body):
    source: Source
    plan: AnalyzedPlan
    findings: list[PlanFinding]
    timed_out: bool = False


class EstimateView(_Body):
    index: IndexCandidate
    estimated_cost_ratio: float | None  # HypoPG estimate, not a measurement
    used_in_hypothetical_plan: bool | None


class RecommendResponse(_Body):
    source: Source
    picks: list[IndexCandidate]  # best first; empty means "add no index"
    estimates: list[EstimateView]
    seconds: dict[str, float] | None = None  # live runs only


class BenchmarkRequest(QueryRef):
    candidate: IndexCandidate


class JobCreated(_Body):
    job_id: int


class JobView(_Body):
    id: int
    kind: str
    status: Literal["queued", "running", "done", "failed"]
    request: dict[str, Any]
    result: Measured | None
    error: str | None


class OptimizeRequest(_Body):
    """`items` name the workload's reads and writes by id (`query_id`); weights are
    executions per period. Items carrying `sql` are rejected."""

    database_id: str = Field(min_length=1, max_length=64)
    items: list[WorkloadItem] = Field(min_length=1, max_length=200)
    storage_budget_bytes: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _ids_only(self) -> Self:
        if any(i.sql is not None for i in self.items):
            raise ValueError("SQL text is not accepted; name items by query_id")
        return self


class OptimizeResponse(_Body):
    source: Literal["predicted"]  # calibrated HypoPG estimates, never measured here
    set: list[int]  # positions in the workload's `indexes`
    indexes: list[IndexCandidate]
    bytes: int
    predicted_net_ms: float
    predicted_read_saved_ms: float
    predicted_write_added_ms: float
