from querydatabase.candidates.ddl import INDEX_PREFIX, create_index, index_name
from querydatabase.candidates.rules import MAX_CANDIDATES_PER_QUERY, rule_candidates
from querydatabase.catalog import TableInfo
from querydatabase.contracts import IndexCandidate, QueryFeatures, TableFeatures


def info(indexes: tuple[tuple[str, ...], ...] = (), **distinct: float) -> TableInfo:
    return TableInfo(rows=1e5, distinct=distinct, indexes=indexes)


def keys(candidates: list[IndexCandidate]) -> list[tuple[tuple[str, ...], tuple[str, ...]]]:
    return [(c.columns, c.include) for c in candidates]


ORDERS = TableFeatures(
    schema_name="public",
    table="orders",
    equality=("status", "customer_id"),
    range=("created_at",),
    join=("customer_id",),
    order_by=("created_at",),
    referenced=("status", "customer_id", "created_at", "total"),
)


def test_rule_order_and_selectivity() -> None:
    # customer_id has more distinct values, so it leads.
    result = keys(
        rule_candidates(
            QueryFeatures(tables=(ORDERS,)), {"orders": info(status=5, customer_id=2e4)}
        )
    )
    assert result[0] == (("customer_id", "status", "created_at"), ())
    assert (("customer_id", "status"), ()) in result  # join column first, then equality
    assert (("customer_id",), ()) in result
    assert (("customer_id", "status", "created_at"), ("total",)) in result  # covering
    assert all(
        c.source == "rule"
        for c in rule_candidates(QueryFeatures(tables=(ORDERS,)), {"orders": info()})
    )


def test_existing_prefix_index_is_skipped() -> None:
    table = TableFeatures(schema_name="public", table="t", equality=("a",), referenced=("a",))
    covered = rule_candidates(QueryFeatures(tables=(table,)), {"t": info(indexes=(("a", "b"),))})
    assert covered == []
    not_prefix = rule_candidates(QueryFeatures(tables=(table,)), {"t": info(indexes=(("b", "a"),))})
    assert keys(not_prefix) == [(("a",), ())]


def test_key_columns_capped_at_four() -> None:
    table = TableFeatures(
        schema_name="public", table="t", equality=("a", "b", "c", "d", "e"), referenced=()
    )
    assert all(
        len(c.columns) <= 4 for c in rule_candidates(QueryFeatures(tables=(table,)), {"t": info()})
    )


def test_cap_and_interleaving_across_tables() -> None:
    wide = TableFeatures(
        schema_name="public",
        table="wide",
        equality=tuple(f"c{i}" for i in range(30)),
        referenced=(),
    )
    small = TableFeatures(schema_name="public", table="small", equality=("x",), referenced=("x",))
    result = rule_candidates(QueryFeatures(tables=(wide, small)), {"wide": info(), "small": info()})
    assert len(result) == MAX_CANDIDATES_PER_QUERY
    assert "small" in {c.table for c in result}


def test_tables_without_info_are_skipped() -> None:
    assert rule_candidates(QueryFeatures(tables=(ORDERS,)), {}) == []


def test_ddl_quotes_identifiers_and_names_are_stable() -> None:
    candidate = IndexCandidate(
        schema_name="tpch",
        table="lineitem",
        columns=("l_partkey",),
        include=("l_quantity",),
        source="llm",
    )
    statement = create_index(candidate).as_string()
    name = index_name(candidate)
    assert statement == (
        f'CREATE INDEX "{name}" ON "tpch"."lineitem" ("l_partkey") INCLUDE ("l_quantity")'
    )
    assert name.startswith(INDEX_PREFIX) and len(name) == len(INDEX_PREFIX) + 12
    same = candidate.model_copy(update={"source": "rule"})
    assert index_name(same) == name
