"""Join Order Benchmark: the May 2013 IMDB snapshot and its 113 queries, in schema `job`.

The IMDB data is licensed for non-commercial use, so it is downloaded into data/raw/
and never committed or published. The queries come from a pinned commit of
gregrahn/join-order-benchmark, which has no licence file, so they are downloaded too.
Tables get primary keys only, matching TPC-H: indexes are what the advisor proposes.
"""

import json
import tarfile
import time
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

from querydatabase.datagen.queries import GeneratedQuery
from querydatabase.datasets.raw import fetch, schema_bytes

SCHEMA = "job"
DATA_URL = "https://event.cwi.nl/da/job/imdb.tgz"
DATA_SHA256 = "25f9d893c54f903366e0c263f88db0d429dbc2b159d4987ebc1e203242a7e988"
QUERIES_COMMIT = "a39603662e023e449cb2121997a5034df9e02ebf"
QUERIES_URL = f"https://codeload.github.com/gregrahn/join-order-benchmark/tar.gz/{QUERIES_COMMIT}"


def _query_files(raw_dir: Path) -> dict[str, str]:
    """schema.sql and the query files from the pinned commit, by file name."""
    archive = fetch(QUERIES_URL, raw_dir / f"join-order-benchmark-{QUERIES_COMMIT[:12]}.tgz")
    with tarfile.open(archive, "r:gz") as tar:
        return {
            Path(m.name).name: tar.extractfile(m).read().decode()  # type: ignore[union-attr]
            for m in tar.getmembers()
            if m.isfile() and m.name.endswith(".sql")
        }


def workload(raw_dir: Path) -> list[GeneratedQuery]:
    """The 113 queries (1a..33c) as a workload; shape "job" marks hand-written queries."""
    files = _query_files(raw_dir)
    ids = sorted(
        (n.removesuffix(".sql") for n in files if n[0].isdigit()),
        key=lambda i: (int(i[:-1]), i[-1]),  # "2a" before "10a"
    )
    return [
        GeneratedQuery(
            query_id=f"{SCHEMA}-{i}",
            schema=SCHEMA,
            shape="job",
            sql=files[f"{i}.sql"].strip().rstrip(";").strip(),
        )
        for i in ids
    ]


def load(dsn: str, raw_dir: Path, manifest_dir: Path | None = None) -> dict[str, Any]:
    """Replace schema `job` with the IMDB snapshot, streamed from the archive."""
    started = time.monotonic()
    schema_sql = _query_files(raw_dir)["schema.sql"]
    archive = fetch(DATA_URL, raw_dir / "imdb.tgz", DATA_SHA256)
    ident = sql.Identifier(SCHEMA)
    with psycopg.connect(dsn) as conn:
        conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(ident))
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(ident))
        conn.execute(sql.SQL("SET search_path = {}").format(ident))
        conn.execute(schema_sql)  # pinned upstream DDL: CREATE TABLE statements only
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = %s", (SCHEMA,)
            ).fetchall()
        ]
        with tarfile.open(archive, "r|gz") as tar:  # stream: no 3.7 GB unpack on disk
            for member in tar:
                table = Path(member.name).name.removesuffix(".csv")
                if not member.isfile() or table not in tables:
                    continue
                copy_sql = sql.SQL("COPY {} FROM STDIN (FORMAT csv, ESCAPE '\\')").format(
                    sql.Identifier(table)
                )
                source = tar.extractfile(member)
                assert source is not None
                with conn.cursor().copy(copy_sql) as copy:
                    while chunk := source.read(1 << 20):
                        copy.write(chunk)
        conn.commit()

        conn.autocommit = True  # VACUUM cannot run in a transaction
        counts = {}
        for table in sorted(tables):
            name = sql.Identifier(table)
            conn.execute(sql.SQL("VACUUM ANALYZE {}").format(name))
            row = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(name)).fetchone()
            counts[table] = row[0] if row else 0
        size = schema_bytes(conn, SCHEMA)

    manifest = {
        "dataset": "job",
        "schema": SCHEMA,
        "data_url": DATA_URL,
        "data_sha256": DATA_SHA256,
        "queries_commit": QUERIES_COMMIT,
        "licence": "IMDB data: non-commercial use only; never published",
        "row_counts": counts,
        "bytes": size,
        "load_seconds": round(time.monotonic() - started, 1),
    }
    if manifest_dir is not None:
        manifest_dir.mkdir(parents=True, exist_ok=True)
        (manifest_dir / "job.manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest
