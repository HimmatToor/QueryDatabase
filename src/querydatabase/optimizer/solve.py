"""Choose an index set for a weighted workload (SPEC section 9).

Objective, in ms per workload period (weights are executions per period):

    sum_q w_q * (base_q - read_q(S)) - sum_{i in S} write_i,  with bytes(S) <= budget

read_q(S) is the calibrated HypoPG time of query q with every index of S present at
once, so indexes that serve the same query are not double counted. write_i is the
weighted write time index i adds, from measured write batches. Greedy uses the set
costs directly. The exact solver (CP-SAT) uses a facility-location model: each query
is served by its single best index in S, with savings from single-index costs. Both
answers are scored by the same set objective, and the workload replay checks both.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from ortools.sat.python import cp_model

SCALE = 1000  # CP-SAT needs integers: ms -> microseconds
BYTES_UNIT = 1024  # bytes -> KiB


@dataclass(frozen=True)
class Problem:
    queries: Sequence[str]
    weights: Mapping[str, float]
    base_ms: Mapping[str, float]
    bytes: Sequence[int]  # per candidate
    write_ms: Sequence[float]  # weighted write ms per period, per candidate, >= 0
    read_ms: Callable[[str, frozenset[int]], float]  # calibrated read time with a set

    @property
    def size(self) -> int:
        return len(self.bytes)

    def without_writes(self) -> "Problem":
        return Problem(
            self.queries, self.weights, self.base_ms, self.bytes, [0.0] * self.size, self.read_ms
        )


def read_saving(p: Problem, chosen: frozenset[int]) -> float:
    return sum(p.weights[q] * (p.base_ms[q] - p.read_ms(q, chosen)) for q in p.queries)


def objective(p: Problem, chosen: frozenset[int]) -> float:
    return read_saving(p, chosen) - sum(p.write_ms[i] for i in chosen)


def fits(p: Problem, chosen: frozenset[int], budget: int | None) -> bool:
    return budget is None or sum(p.bytes[i] for i in chosen) <= budget


def greedy(p: Problem, budget: int | None) -> frozenset[int]:
    """Add the index with the largest objective gain until none improves it."""
    chosen: frozenset[int] = frozenset()
    current = objective(p, chosen)
    while True:
        best, best_value = None, current
        for i in range(p.size):
            trial = chosen | {i}
            if i in chosen or not fits(p, trial, budget):
                continue
            value = objective(p, trial)
            if value > best_value + 1e-9:
                best, best_value = i, value
        if best is None:
            return chosen
        chosen, current = chosen | {best}, best_value


def savings(p: Problem) -> dict[tuple[str, int], float]:
    """Weighted single-index read saving per (query, candidate), positive ones only."""
    out = {}
    for q in p.queries:
        for i in range(p.size):
            s = p.weights[q] * (p.base_ms[q] - p.read_ms(q, frozenset({i})))
            if s > 0:
                out[q, i] = s
    return out


def facility_value(p: Problem, chosen: frozenset[int]) -> float:
    """The exact solver's model value of a set: each query takes its best single index."""
    s = savings(p)
    served = sum(max((s.get((q, i), 0.0) for i in chosen), default=0.0) for q in p.queries)
    return served - sum(p.write_ms[i] for i in chosen)


@dataclass(frozen=True)
class Exact:
    chosen: frozenset[int]
    model_value: float
    optimal: bool


def exact(p: Problem, budget: int | None, seed: int, seconds: float = 60.0) -> Exact:
    """CP-SAT over the facility-location model (deterministic: one worker, fixed seed)."""
    s = savings(p)
    model = cp_model.CpModel()
    x = [model.new_bool_var(f"x{i}") for i in range(p.size)]
    y = {key: model.new_bool_var(f"y{n}") for n, key in enumerate(s)}
    for (_, i), var in y.items():
        model.add_implication(var, x[i])
    for q in p.queries:
        model.add_at_most_one(var for (qq, _), var in y.items() if qq == q)
    if budget is not None:
        model.add(
            sum(-(-p.bytes[i] // BYTES_UNIT) * x[i] for i in range(p.size)) <= budget // BYTES_UNIT
        )
    model.maximize(
        sum(round(SCALE * s[key]) * var for key, var in y.items())
        # +1: an index that changes nothing costs a microsecond, so it is never chosen
        - sum((round(SCALE * p.write_ms[i]) + 1) * x[i] for i in range(p.size))
    )
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1
    solver.parameters.random_seed = seed
    solver.parameters.max_time_in_seconds = seconds
    status = solver.solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError(f"CP-SAT found no solution: {solver.status_name(status)}")
    chosen = frozenset(i for i in range(p.size) if solver.value(x[i]))
    return Exact(chosen, facility_value(p, chosen), status == cp_model.OPTIMAL)


def first_picks(p: Problem, picks: Mapping[str, int], budget: int | None) -> frozenset[int]:
    """Baseline: each query's top advisor pick, best weighted saving first, within budget."""
    s = savings(p)
    order = sorted(picks.items(), key=lambda qi: -s.get(qi, 0.0))
    chosen: frozenset[int] = frozenset()
    for _, i in order:
        if fits(p, chosen | {i}, budget):
            chosen |= {i}
    return chosen
