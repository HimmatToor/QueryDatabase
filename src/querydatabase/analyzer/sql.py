"""Extract per-table column usage from a SELECT query (feeds rule-based candidates).

Columns are only attributed when they appear bare in a predicate, e.g. `a = 1`.
`lower(a) = 'x'` or `a + 1 > 3` cannot use a plain B-tree index on `a`, so they
only count as referenced. Predicates under OR or NOT are skipped for the same reason.
"""

from collections.abc import Iterator

import sqlglot
from pydantic import ValidationError
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

from querydatabase.contracts import QueryFeatures, TableFeatures

# {table: {column: type}} for one schema, as read from the catalog.
Catalog = dict[str, dict[str, str]]

_ROLES = ("equality", "range", "join", "group_by", "order_by", "referenced")
_RANGE = (exp.GT, exp.GTE, exp.LT, exp.LTE)


class SqlError(ValueError):
    """The query cannot be analyzed: bad syntax, unknown names, or unsupported shape."""


def extract_features(sql: str, catalog: Catalog, schema_name: str = "public") -> QueryFeatures:
    tree = _parse_select(sql)
    try:
        qualify(
            tree,
            db=schema_name,
            schema={schema_name: catalog},
            dialect="postgres",
            quote_identifiers=False,
            identify=False,
        )
    except OptimizeError as exc:
        raise SqlError(str(exc)) from exc

    usage: dict[tuple[str, str], dict[str, list[str]]] = {}
    for scope in traverse_scope(tree):
        if isinstance(scope.expression, exp.Select):
            _collect(scope, usage)

    try:
        return QueryFeatures(
            tables=tuple(
                TableFeatures(schema_name=schema, table=table, **roles)
                for (schema, table), roles in usage.items()
            )
        )
    except ValidationError as exc:
        raise SqlError(f"unsupported identifier: {exc.errors()[0]['input']!r}") from exc


def _parse_select(sql: str) -> exp.Expr:
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="postgres") if s is not None]
    except ParseError as exc:
        raise SqlError(str(exc)) from exc
    if len(statements) != 1:
        raise SqlError(f"expected exactly one statement, got {len(statements)}")
    if not isinstance(statements[0], exp.Query):
        raise SqlError("only SELECT queries are supported")
    return statements[0]


def _collect(scope: Scope, usage: dict[tuple[str, str], dict[str, list[str]]]) -> None:
    def add(role: str, column: exp.Column) -> None:
        table = _base_table(scope, column)
        if table is None:
            return
        roles = usage.setdefault((table.db, table.name), {role: [] for role in _ROLES})
        if column.name not in roles[role]:
            roles[role].append(column.name)

    select = scope.expression
    for column in scope.columns:
        add("referenced", column)

    predicates = [select.args["where"].this] if select.args.get("where") else []
    predicates += [
        join.args["on"] for join in select.args.get("joins") or [] if join.args.get("on")
    ]
    for predicate in predicates:
        for conjunct in _conjuncts(predicate):
            for role, column in _classify(conjunct):
                add(role, column)

    if group := select.args.get("group"):
        for column in group.expressions:
            if isinstance(column, exp.Column):
                add("group_by", column)
    if order := select.args.get("order"):
        # qualify() turns ORDER BY col into a reference to the output column.
        outputs = {e.alias: e.this for e in select.expressions if isinstance(e, exp.Alias)}
        for ordered in order.expressions:
            target: exp.Expr | None = ordered.this
            if isinstance(target, exp.Column) and not target.table:
                target = outputs.get(target.name)
            if isinstance(target, exp.Column):
                add("order_by", target)


def _conjuncts(predicate: exp.Expr) -> Iterator[exp.Expr]:
    if isinstance(predicate, exp.And):
        yield from _conjuncts(predicate.left)
        yield from _conjuncts(predicate.right)
    elif isinstance(predicate, exp.Paren):
        yield from _conjuncts(predicate.this)
    else:
        yield predicate


def _classify(predicate: exp.Expr) -> Iterator[tuple[str, exp.Column]]:
    if isinstance(predicate, exp.EQ):
        left, right = predicate.left, predicate.right
        if isinstance(left, exp.Column) and isinstance(right, exp.Column):
            if left.table != right.table:  # different aliases, including self-joins
                yield "join", left
                yield "join", right
        elif isinstance(left, exp.Column) and _is_constant(right):
            yield "equality", left
        elif isinstance(right, exp.Column) and _is_constant(left):
            yield "equality", right
    elif isinstance(predicate, _RANGE):
        left, right = predicate.left, predicate.right
        if isinstance(left, exp.Column) and _is_constant(right):
            yield "range", left
        elif isinstance(right, exp.Column) and _is_constant(left):
            yield "range", right
    elif isinstance(predicate, exp.Between) and isinstance(predicate.this, exp.Column):
        yield "range", predicate.this
    elif isinstance(predicate, exp.In) and isinstance(predicate.this, exp.Column):
        yield ("join" if predicate.args.get("query") else "equality"), predicate.this
    elif (
        isinstance(predicate, exp.Is)
        and isinstance(predicate.this, exp.Column)
        and isinstance(predicate.expression, exp.Null)
    ):
        yield "equality", predicate.this


def _is_constant(expression: exp.Expr) -> bool:
    """No column of this row: literals, casts of literals, parameters, scalar subqueries."""
    return isinstance(expression, exp.Subquery) or expression.find(exp.Column) is None


def _base_table(scope: Scope | None, column: exp.Column) -> exp.Table | None:
    """The base table a column comes from, looking outward for correlated references.

    Returns None for columns of CTEs and derived tables, and for output aliases.
    """
    while scope is not None:
        source = scope.sources.get(column.table)
        if source is not None:
            return source if isinstance(source, exp.Table) else None
        scope = scope.parent
    return None
