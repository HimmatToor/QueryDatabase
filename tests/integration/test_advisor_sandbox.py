"""The whole advisor on the fixtures schema; skipped without the local model files."""

import psycopg
import pytest

from querydatabase.advisor import CONFIG_PATH, Advisor, Config
from querydatabase.config import Settings

SQL = "SELECT count(*) FROM orders WHERE customer_id = 42"


def models_present() -> bool:
    config = Config.load(CONFIG_PATH)
    return config.generator_path.exists() and config.ranker_path.exists()


@pytest.mark.skipif(not models_present(), reason="advisor model files not present")
def test_advisor_recommends_only_validated_candidates(settings: Settings) -> None:
    advisor = Advisor(Config.load(), threads=4)
    with psycopg.connect(settings.sandbox_runner_dsn, autocommit=True) as conn:
        advice = advisor.advise(conn, SQL, "fixtures")
    keys = {e.candidate.key for e in advice.estimates}
    assert all(c.key in keys for c in advice.picks) and len(advice.picks) <= 3
    assert {"probe", "generate", "estimate", "rank", "total"} <= set(advice.seconds)
