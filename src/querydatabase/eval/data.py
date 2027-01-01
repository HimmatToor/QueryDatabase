"""Labelled records for one split. The test split was sealed until phase 6."""

from pathlib import Path
from typing import Any

from querydatabase.datagen import splits
from querydatabase.datagen.label import read_records

LABELS_DIR = Path("data/labels")
TEST_SPLIT_OPEN = True  # opened in phase 6 after the advisor was frozen (config/advisor.json)


def schemas(split: str, manifest: Path = splits.MANIFEST) -> list[str]:
    if split == "test" and not TEST_SPLIT_OPEN:
        raise ValueError("the test split is sealed until phase 6")
    return sorted(s for s, owner in splits.load(manifest).items() if owner == split)


def load(
    split: str, labels_dir: Path = LABELS_DIR, manifest: Path = splits.MANIFEST
) -> list[dict[str, Any]]:
    """Labelled records of every schema in the split, in file order."""
    return [
        r
        for schema in schemas(split, manifest)
        for r in read_records(labels_dir / f"{schema}.jsonl")
        if r["status"] == "labelled"
    ]
