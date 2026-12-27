"""Small deterministic tables in schema `fixtures` (no randomness, no download)."""

from importlib.resources import files

import psycopg

SCHEMA = "fixtures"


def load(dsn: str) -> None:
    """Replace schema `fixtures` with freshly generated tables."""
    with psycopg.connect(dsn) as conn:
        conn.execute(files(__package__).joinpath("fixtures.sql").read_text())
