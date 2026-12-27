from collections.abc import Iterator

import psycopg
import pytest

from querydatabase.config import Settings


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/integration" in str(item.path):
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings.from_env()


@pytest.fixture
def ddl_conn(settings: Settings) -> Iterator[psycopg.Connection]:
    with psycopg.connect(settings.sandbox_ddl_dsn, autocommit=True) as conn:
        yield conn
