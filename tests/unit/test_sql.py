import pytest

from querydatabase.analyzer.sql import SqlError, extract_features
from querydatabase.catalog import Catalog
from querydatabase.contracts import TableFeatures

CATALOG: Catalog = {
    "customer": {"c_custkey": "int", "c_name": "text", "c_region": "int"},
    "orders": {
        "o_orderkey": "int",
        "o_custkey": "int",
        "o_status": "text",
        "o_date": "date",
        "o_total": "numeric",
        "o_parent": "int",
    },
}


def features(sql: str) -> dict[str, TableFeatures]:
    return {t.table: t for t in extract_features(sql, CATALOG).tables}


def test_equality_range_order_and_group() -> None:
    orders = features(
        "SELECT o_status, count(*) FROM orders "
        "WHERE o_custkey = 42 AND o_date >= DATE '1995-01-01' AND o_total BETWEEN 1 AND 9 "
        "GROUP BY o_status ORDER BY o_status"
    )["orders"]
    assert orders.equality == ("o_custkey",)
    assert orders.range == ("o_date", "o_total")
    assert orders.group_by == ("o_status",)
    assert orders.order_by == ("o_status",)
    assert orders.schema_name == "public"
    assert set(orders.referenced) == {"o_status", "o_custkey", "o_date", "o_total"}


def test_join_columns_in_on_and_where() -> None:
    explicit = features(
        "SELECT c_name FROM customer c JOIN orders o ON o.o_custkey = c.c_custkey "
        "WHERE c.c_region = 3"
    )
    implicit = features(
        "SELECT c_name FROM customer, orders WHERE o_custkey = c_custkey AND c_region = 3"
    )
    for result in (explicit, implicit):
        assert result["orders"].join == ("o_custkey",)
        assert result["customer"].join == ("c_custkey",)
        assert result["customer"].equality == ("c_region",)


def test_self_join_is_a_join() -> None:
    orders = features(
        "SELECT a.o_orderkey FROM orders a JOIN orders b ON a.o_parent = b.o_orderkey"
    )["orders"]
    assert set(orders.join) == {"o_parent", "o_orderkey"}


def test_in_list_is_equality_and_in_subquery_is_join() -> None:
    result = features(
        "SELECT c_name FROM customer WHERE c_region IN (1, 2) "
        "AND c_custkey IN (SELECT o_custkey FROM orders WHERE o_status = 'F')"
    )
    assert result["customer"].equality == ("c_region",)
    assert result["customer"].join == ("c_custkey",)
    assert result["orders"].equality == ("o_status",)


def test_correlated_subquery_resolves_outer_column() -> None:
    result = features(
        "SELECT c_name FROM customer c WHERE EXISTS "
        "(SELECT 1 FROM orders o WHERE o.o_custkey = c.c_custkey AND o.o_total > 100)"
    )
    assert result["orders"].join == ("o_custkey",)
    assert result["orders"].range == ("o_total",)
    assert result["customer"].join == ("c_custkey",)


def test_scalar_subquery_compares_as_constant() -> None:
    orders = features("SELECT * FROM orders WHERE o_total = (SELECT max(o_total) FROM orders)")[
        "orders"
    ]
    assert orders.equality == ("o_total",)


def test_expressions_and_or_are_not_indexable() -> None:
    orders = features(
        "SELECT o_orderkey FROM orders WHERE lower(o_status) = 'f' "
        "AND (o_custkey = 1 OR o_custkey = 2) AND NOT o_total > 5 AND o_total + 1 > 3"
    )["orders"]
    assert orders.equality == ()
    assert orders.range == ()
    assert "o_status" in orders.referenced


def test_is_null_is_equality() -> None:
    assert features("SELECT 1 FROM orders WHERE o_date IS NULL")["orders"].equality == ("o_date",)


def test_cte_columns_map_back_to_base_table_inside_cte() -> None:
    result = features(
        "WITH totals AS (SELECT o_custkey, sum(o_total) AS t FROM orders "
        "WHERE o_status = 'F' GROUP BY o_custkey) "
        "SELECT c_name FROM customer JOIN totals ON totals.o_custkey = c_custkey WHERE t > 10"
    )
    assert result["orders"].equality == ("o_status",)
    assert result["orders"].group_by == ("o_custkey",)
    assert result["customer"].join == ("c_custkey",)


def test_order_by_alias_or_position_is_skipped() -> None:
    orders = features("SELECT o_custkey, sum(o_total) AS s FROM orders GROUP BY 1 ORDER BY s")[
        "orders"
    ]
    assert orders.order_by == ()


@pytest.mark.parametrize(
    "sql",
    [
        "SELEC 1",
        "SELECT 1; SELECT 2",
        "DELETE FROM orders",
        "SELECT nope FROM orders",
        "SELECT * FROM missing_table WHERE x = 1",
    ],
)
def test_rejects_unanalyzable(sql: str) -> None:
    with pytest.raises(SqlError):
        extract_features(sql, CATALOG)
