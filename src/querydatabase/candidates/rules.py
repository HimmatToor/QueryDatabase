"""Rule-based B-tree candidates from how a query uses each table's columns.

Rules, in priority order (earlier rules survive the per-query cap):
1. equality columns, most selective first, then one range column
2. a join column followed by the equality columns (inner side of a nested loop)
3. equality columns followed by the ORDER BY columns
4. every single filter or join column
5. GROUP BY columns
6. a covering version of rule 1 that INCLUDEs the remaining referenced columns
Candidates that an existing index already covers as a key prefix are dropped.
"""

from collections.abc import Iterator, Sequence

from querydatabase.catalog import TableInfo
from querydatabase.contracts import MAX_KEY_COLUMNS, IndexCandidate, QueryFeatures, TableFeatures

MAX_CANDIDATES_PER_QUERY = 20
MAX_INCLUDE_COLUMNS = 3


def rule_candidates(features: QueryFeatures, tables: dict[str, TableInfo]) -> list[IndexCandidate]:
    """Deduplicated candidates for every table the query reads, capped per query."""
    per_table = [
        list(_table_candidates(table, tables[table.table]))
        for table in features.tables
        if table.table in tables
    ]
    # Interleave tables so one wide table cannot use up the whole budget.
    seen: set[object] = set()
    result: list[IndexCandidate] = []
    for rank in range(max((len(c) for c in per_table), default=0)):
        for candidates in per_table:
            if rank < len(candidates) and candidates[rank].key not in seen:
                seen.add(candidates[rank].key)
                result.append(candidates[rank])
    return result[:MAX_CANDIDATES_PER_QUERY]


def _table_candidates(table: TableFeatures, info: TableInfo) -> Iterator[IndexCandidate]:
    equality = sorted(table.equality, key=lambda c: -info.distinct.get(c, 0.0))
    seen: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()

    def make(columns: Sequence[str], include: Sequence[str] = ()) -> IndexCandidate | None:
        key = tuple(dict.fromkeys(columns))[:MAX_KEY_COLUMNS]  # dedupe, keep order
        extra = tuple(c for c in include if c not in key)
        if not key or (key, extra) in seen or _covered(key, extra, info):
            return None
        seen.add((key, extra))
        return IndexCandidate(
            schema_name=table.schema_name,
            table=table.table,
            columns=key,
            include=extra,
            source="rule",
        )

    primary = [*equality, *table.range[:1]]
    proposals: list[tuple[Sequence[str], Sequence[str]]] = [(primary, ())]
    proposals += [([join, *equality], ()) for join in table.join]
    if table.order_by:
        proposals.append(([*equality, *table.order_by], ()))
    proposals += [([column], ()) for column in (*equality, *table.range, *table.join)]
    if table.group_by:
        proposals.append((table.group_by, ()))
    extra = [c for c in table.referenced if c not in primary]
    if primary and 0 < len(extra) <= MAX_INCLUDE_COLUMNS:
        proposals.append((primary, extra))

    for columns, include in proposals:
        if (candidate := make(columns, include)) is not None:
            yield candidate


def _covered(columns: tuple[str, ...], include: tuple[str, ...], info: TableInfo) -> bool:
    """An existing index starts with these key columns (and nothing must be included)."""
    return not include and any(index[: len(columns)] == columns for index in info.indexes)
