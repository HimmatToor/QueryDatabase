"""Data contracts shared by every module (SPEC section 5).

All contracts are frozen and reject unknown fields, so a value that passes
validation here can be trusted downstream. Sequences are tuples so that
frozen models are hashable (used to dedupe candidates).
"""

from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

# Lower-case, unquoted Postgres identifier. Anything else is rejected rather
# than quoted, which keeps rendered DDL predictable.
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z_][a-z0-9_]{0,62}$")]

MAX_KEY_COLUMNS = 4
MAX_INDEX_COLUMNS = 32  # Postgres INDEX_MAX_KEYS, key plus INCLUDE columns


class _Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class IndexCandidate(_Contract):
    """A B-tree index proposal. DDL is only ever rendered from this model."""

    schema_name: Identifier = "public"
    table: Identifier
    columns: tuple[Identifier, ...] = Field(min_length=1, max_length=MAX_KEY_COLUMNS)
    include: tuple[Identifier, ...] = ()
    source: Literal["rule", "llm", "both"]

    @model_validator(mode="after")
    def _check_columns(self) -> Self:
        if len(set(self.columns)) != len(self.columns):
            raise ValueError("key columns must not repeat")
        if len(set(self.include)) != len(self.include):
            raise ValueError("include columns must not repeat")
        if set(self.columns) & set(self.include):
            raise ValueError("include columns must not also be key columns")
        if len(self.columns) + len(self.include) > MAX_INDEX_COLUMNS:
            raise ValueError(f"an index has at most {MAX_INDEX_COLUMNS} columns")
        return self

    @property
    def key(self) -> tuple[str, str, tuple[str, ...], frozenset[str]]:
        """Identity for deduplication: ignores source and INCLUDE order."""
        return (self.schema_name, self.table, self.columns, frozenset(self.include))


class PlanFinding(_Contract):
    kind: Literal[
        "seq_scan", "row_misestimate", "disk_sort", "nested_loop_blowup", "filter_after_scan"
    ]
    node_id: str = Field(pattern=r"^\d+(\.\d+)*$")  # path in the plan tree, e.g. "0.1.0"
    severity: float = Field(ge=0.0, le=1.0)  # node's exclusive share of execution time
    evidence: dict[str, Any]


class Measurement(_Contract):
    query_id: str = Field(min_length=1)
    candidate: IndexCandidate
    status: Literal[
        "ok", "baseline_timeout", "candidate_timeout", "unstable", "build_failed", "error"
    ]
    baseline_ms: tuple[float, ...]  # both baseline passes, pooled
    candidate_ms: tuple[float, ...]
    speedup: float | None  # median baseline / median candidate
    ci_low: float | None
    ci_high: float | None
    index_used: bool
    index_bytes: int = Field(ge=0)
    build_ms: float = Field(ge=0.0)
    attempts: int = Field(ge=1)  # > 1 when baseline drift forced a retry
    environment_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def _check_status(self) -> Self:
        stats = (self.speedup, self.ci_low, self.ci_high)
        if self.status == "ok":
            if self.speedup is None or self.ci_low is None or self.ci_high is None:
                raise ValueError("an ok measurement needs speedup and confidence interval")
            if not 0 < self.ci_low <= self.ci_high:
                raise ValueError("confidence interval must satisfy 0 < ci_low <= ci_high")
            if not self.baseline_ms or not self.candidate_ms:
                raise ValueError("an ok measurement needs timings on both sides")
        elif any(value is not None for value in stats):
            raise ValueError("speedup and interval are only set when status is ok")
        if any(ms <= 0 for ms in (*self.baseline_ms, *self.candidate_ms)):
            raise ValueError("timings must be positive")
        return self


class WorkloadItem(_Contract):
    """A weighted query. Public mode sets query_id; raw sql is local mode only."""

    query_id: str | None = Field(default=None, min_length=1)
    sql: str | None = Field(default=None, min_length=1)
    kind: Literal["read", "write"]
    weight: float = Field(gt=0.0)

    @model_validator(mode="after")
    def _check_reference(self) -> Self:
        if (self.query_id is None) == (self.sql is None):
            raise ValueError("set exactly one of query_id and sql")
        return self
