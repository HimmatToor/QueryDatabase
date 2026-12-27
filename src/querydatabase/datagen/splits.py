"""Schema-level splits and the leakage test.

Splits are assigned once by a seeded shuffle of the domains, before any labelling,
and committed in data/splits.manifest.json. Every query inherits its schema's split.
"""

import hashlib
import json
import random
from collections import defaultdict
from collections.abc import Iterable, Mapping
from itertools import combinations
from pathlib import Path
from typing import Any, Literal

import sqlglot
from sqlglot import exp

from querydatabase.datagen.schemas import DOMAINS

Split = Literal["train", "validation", "test"]
MANIFEST = Path("data/splits.manifest.json")
VALIDATION_SCHEMAS = 3
TEST_SCHEMAS = 3
MAX_SCHEMA_SIMILARITY = 0.5
FIXED = {"tpch_sf1": "train", "job": "test", "stackexchange": "test"}


def assign(seed: int = 2026) -> dict[str, Split]:
    domains = sorted(DOMAINS)
    random.Random(f"splits:{seed}").shuffle(domains)
    splits: dict[str, Split] = {}
    for i, domain in enumerate(domains):
        if i < VALIDATION_SCHEMAS:
            splits[f"syn_{domain}"] = "validation"
        elif i < VALIDATION_SCHEMAS + TEST_SCHEMAS:
            splits[f"syn_{domain}"] = "test"
        else:
            splits[f"syn_{domain}"] = "train"
    splits.update(FIXED)  # type: ignore[arg-type]
    return dict(sorted(splits.items()))


def write_manifest(seed: int = 2026, path: Path = MANIFEST) -> dict[str, Any]:
    manifest = {"seed": seed, "method": "seeded shuffle of domains", "splits": assign(seed)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def load(path: Path = MANIFEST) -> dict[str, Split]:
    splits: dict[str, Split] = json.loads(path.read_text())["splits"]
    return splits


def template_hash(sql: str) -> str:
    """Hash of the query with every literal replaced, so parameter variants collide."""
    tree = sqlglot.parse_one(sql, dialect="postgres")
    tree = tree.transform(lambda node: exp.Placeholder() if isinstance(node, exp.Literal) else node)
    normalized = tree.sql(dialect="postgres", normalize=True, pretty=False)
    return hashlib.sha256(normalized.encode()).hexdigest()[:16]


def leakage_report(
    splits: Mapping[str, Split],
    schema_columns: Mapping[str, set[tuple[str, str]]],
    queries: Iterable[tuple[str, str]],
) -> dict[str, Any]:
    """Checks: every query's schema has one split; no template in two splits; no two
    schemas in different splits share more than half their (table, column) pairs."""
    queries = list(queries)
    unknown = sorted({schema for schema, _ in queries if schema not in splits})
    templates: dict[str, set[str]] = defaultdict(set)
    count = 0
    for schema, sql in queries:
        if schema in splits:
            templates[template_hash(sql)].add(splits[schema])
            count += 1
    shared = [h for h, owners in templates.items() if len(owners) > 1]

    similar = []
    for a, b in combinations(sorted(schema_columns), 2):
        if a in splits and b in splits and splits[a] != splits[b]:
            union = schema_columns[a] | schema_columns[b]
            score = len(schema_columns[a] & schema_columns[b]) / len(union) if union else 0.0
            if score > MAX_SCHEMA_SIMILARITY:
                similar.append({"schemas": [a, b], "jaccard": round(score, 3)})

    return {
        "passed": not unknown and not shared and not similar,
        "queries": count,
        "templates": len(templates),
        "schemas_without_split": unknown,
        "templates_in_several_splits": len(shared),
        "similar_schemas_across_splits": similar,
        "split_sizes": {
            split: sorted(s for s, v in splits.items() if v == split)
            for split in ("train", "validation", "test")
        },
    }
