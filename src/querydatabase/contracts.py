"""Data contracts shared by every module; modules communicate only through these.

All contracts are frozen and reject unknown fields, so a value that passes
validation here can be trusted downstream. Sequences are tuples so that
frozen models are hashable (used to dedupe candidates).
"""

from collections.abc import Iterator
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
    baseline_ms: tuple[float, ...]  # both baseline passes pooled, or the faster pass (see basis)
    # "faster_pass": baselines kept drifting, so the candidate was compared with the
    # faster baseline pass only, which can only understate the speedup.
    baseline_basis: Literal["pooled", "faster_pass"] = "pooled"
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


class PlanNode(_Contract):
    """One node of an EXPLAIN (FORMAT JSON) plan. Actual fields are None without ANALYZE."""

    node_id: str = Field(pattern=r"^\d+(\.\d+)*$")
    node_type: str
    relation: str | None = None
    index_name: str | None = None
    parent_relationship: str | None = None
    plan_rows: float
    total_cost: float
    actual_rows: float | None = None  # per loop
    actual_loops: float | None = None
    inclusive_ms: float | None = None  # actual total time x loops
    exclusive_ms: float | None = None  # inclusive minus children, clamped at 0
    rows_removed_by_filter: float | None = None  # per loop
    rows_removed_by_recheck: float | None = None  # per loop
    details: dict[str, Any] = {}
    children: tuple["PlanNode", ...] = ()

    def walk(self) -> "Iterator[PlanNode]":
        """This node and all descendants, depth first."""
        yield self
        for child in self.children:
            yield from child.walk()


class AnalyzedPlan(_Contract):
    root: PlanNode
    analyzed: bool  # EXPLAIN ANALYZE; detectors only run when true
    execution_ms: float | None = None
    planning_ms: float | None = None


class TableFeatures(_Contract):
    """How one base table's columns are used by a query, in first-seen order."""

    schema_name: Identifier
    table: Identifier
    equality: tuple[Identifier, ...] = ()  # col = const, IN (list), IS NULL
    range: tuple[Identifier, ...] = ()  # <, <=, >, >=, BETWEEN
    join: tuple[Identifier, ...] = ()  # col = other table's col, IN (subquery)
    group_by: tuple[Identifier, ...] = ()
    order_by: tuple[Identifier, ...] = ()
    referenced: tuple[Identifier, ...] = ()  # every column used, for covering indexes


class QueryFeatures(_Contract):
    tables: tuple[TableFeatures, ...]


class Analysis(_Contract):
    features: QueryFeatures | None
    plan: AnalyzedPlan
    findings: tuple[PlanFinding, ...]
    timed_out: bool = False  # ANALYZE hit the statement timeout; plan is plain EXPLAIN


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
