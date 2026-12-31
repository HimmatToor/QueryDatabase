import json
from pathlib import Path

import pytest

from querydatabase import advisor


def write_config(tmp_path: Path, generator_sha: str) -> Path:
    (tmp_path / "g.gguf").write_bytes(b"model")
    (tmp_path / "r.txt").write_bytes(b"ranker")
    path = tmp_path / "advisor.json"
    path.write_text(
        json.dumps(
            {
                "generator": {"path": str(tmp_path / "g.gguf"), "sha256": generator_sha},
                "ranker": {
                    "path": str(tmp_path / "r.txt"),
                    "sha256": advisor.sha256(tmp_path / "r.txt"),
                    "threshold": 1.5,
                },
                "combination": "gated_strict",
                "seed": 7,
            }
        )
    )
    return path


def test_config_loads_and_a_changed_model_file_is_refused(tmp_path: Path) -> None:
    config = advisor.Config.load(write_config(tmp_path, "0" * 64))
    assert config.strict and config.threshold == 1.5 and config.seed == 7
    with pytest.raises(ValueError, match="sha256"):
        advisor.Advisor(config)


def test_random_variations_are_seeded_by_the_query_text() -> None:
    assert advisor.sql_seed(7, "SELECT 1") == advisor.sql_seed(7, "SELECT 1")
    assert advisor.sql_seed(7, "SELECT 1") != advisor.sql_seed(7, "SELECT 2")
