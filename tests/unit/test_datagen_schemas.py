import re

import pytest

from querydatabase.datagen.schemas import DOMAINS, MAX_ROWS, Schema, all_schemas, generate

IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
SCHEMAS = all_schemas()


def test_one_schema_per_domain() -> None:
    assert len(SCHEMAS) == len(DOMAINS) == 24
    assert len({s.name for s in SCHEMAS}) == 24


def test_generation_is_deterministic() -> None:
    assert generate("clinic", 2026) == generate("clinic", 2026)
    assert generate("clinic", 2026) != generate("clinic", 2027)


@pytest.mark.parametrize("schema", SCHEMAS, ids=lambda s: s.name)
def test_schema_is_well_formed(schema: Schema) -> None:
    names = {t.name for t in schema.tables}
    assert len(names) == len(schema.tables)
    for table in schema.tables:
        assert IDENTIFIER.match(table.name)
        columns = [c.name for c in table.columns]
        assert len(set(columns)) == len(columns), f"duplicate column in {table.name}"
        assert columns[0] == "id"
        assert all(IDENTIFIER.match(c) for c in columns)
        assert 10 <= table.rows <= MAX_ROWS
        for column in table.columns:
            if column.references:
                assert column.references in names
        for index in table.indexes:
            assert set(index) <= set(columns)
    estimated = sum(t.rows * (32 + 12 * len(t.columns)) for t in schema.tables) / 1e9
    assert 0.25 <= estimated <= 1.6


def test_scale_shrinks_for_tests() -> None:
    small = generate("banking", 2026, scale=0.01)
    assert max(t.rows for t in small.tables) < 100_000


def test_naming_varies_between_schemas() -> None:
    status_names = {
        c.name for s in SCHEMAS for t in s.tables for c in t.columns if c.role == "status"
    }
    assert len(status_names) > 1
