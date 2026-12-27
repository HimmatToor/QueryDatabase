"""One Stack Exchange site from the last official dump, in schema `stackexchange`.

The dump is CC BY-SA (2.5/3.0/4.0 by post date): rows are never committed, and any
published derivative must carry the same licence with attribution. PostHistory is
skipped (revision text only). Tables get primary keys only; relationships are
metadata, as for TPC-H, because the dump has dangling references.
"""

import json
import subprocess
import time
import xml.etree.ElementTree as ET  # expat refuses external entities and caps expansion
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any

import psycopg
from psycopg import sql

from querydatabase.datasets.raw import fetch, schema_bytes

SCHEMA = "stackexchange"
SITE = "dba.stackexchange.com"
DATA_URL = f"https://archive.org/download/stackexchange/{SITE}.7z"  # April 2024 release
DATA_SHA256 = "4db21874f8bad5e6cfc4dcba9c6489bd27a571cbec62f402f0a7b7ebb702bc0e"

# table -> (dump file, [(XML attribute, column type)]); columns are snake_case attributes.
TABLES: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "users": (
        "Users.xml",
        [
            ("Id", "integer"),
            ("Reputation", "integer"),
            ("CreationDate", "timestamp"),
            ("DisplayName", "text"),
            ("LastAccessDate", "timestamp"),
            ("WebsiteUrl", "text"),
            ("Location", "text"),
            ("AboutMe", "text"),
            ("Views", "integer"),
            ("UpVotes", "integer"),
            ("DownVotes", "integer"),
            ("AccountId", "integer"),
        ],
    ),
    "posts": (
        "Posts.xml",
        [
            ("Id", "integer"),
            ("PostTypeId", "smallint"),
            ("AcceptedAnswerId", "integer"),
            ("ParentId", "integer"),
            ("CreationDate", "timestamp"),
            ("Score", "integer"),
            ("ViewCount", "integer"),
            ("Body", "text"),
            ("OwnerUserId", "integer"),
            ("LastEditorUserId", "integer"),
            ("LastEditDate", "timestamp"),
            ("LastActivityDate", "timestamp"),
            ("Title", "text"),
            ("Tags", "text"),
            ("AnswerCount", "integer"),
            ("CommentCount", "integer"),
            ("ClosedDate", "timestamp"),
            ("CommunityOwnedDate", "timestamp"),
            ("ContentLicense", "text"),
        ],
    ),
    "comments": (
        "Comments.xml",
        [
            ("Id", "integer"),
            ("PostId", "integer"),
            ("Score", "integer"),
            ("Text", "text"),
            ("CreationDate", "timestamp"),
            ("UserId", "integer"),
            ("ContentLicense", "text"),
        ],
    ),
    "votes": (
        "Votes.xml",
        [
            ("Id", "integer"),
            ("PostId", "integer"),
            ("VoteTypeId", "smallint"),
            ("UserId", "integer"),
            ("CreationDate", "timestamp"),
            ("BountyAmount", "integer"),
        ],
    ),
    "badges": (
        "Badges.xml",
        [
            ("Id", "integer"),
            ("UserId", "integer"),
            ("Name", "text"),
            ("Date", "timestamp"),
            ("Class", "smallint"),
            ("TagBased", "boolean"),
        ],
    ),
    "tags": (
        "Tags.xml",
        [
            ("Id", "integer"),
            ("TagName", "text"),
            ("Count", "integer"),
            ("ExcerptPostId", "integer"),
            ("WikiPostId", "integer"),
        ],
    ),
    "post_links": (
        "PostLinks.xml",
        [
            ("Id", "integer"),
            ("CreationDate", "timestamp"),
            ("PostId", "integer"),
            ("RelatedPostId", "integer"),
            ("LinkTypeId", "smallint"),
        ],
    ),
}

# (table, column, ref_table, ref_column), for the query generator.
FOREIGN_KEYS = (
    ("posts", "owner_user_id", "users", "id"),
    ("posts", "parent_id", "posts", "id"),
    ("comments", "post_id", "posts", "id"),
    ("comments", "user_id", "users", "id"),
    ("votes", "post_id", "posts", "id"),
    ("badges", "user_id", "users", "id"),
    ("post_links", "post_id", "posts", "id"),
    ("post_links", "related_post_id", "posts", "id"),
)


def snake(attribute: str) -> str:
    """OwnerUserId -> owner_user_id."""
    return "".join(f"_{c}" if c.isupper() and i else c for i, c in enumerate(attribute)).lower()


def rows(source: IO[bytes], attributes: list[str]) -> Iterator[tuple[str | None, ...]]:
    """Yield one tuple per <row .../> element; missing attributes are NULL."""
    for _, element in ET.iterparse(source):
        if element.tag == "row":
            yield tuple(element.get(a) for a in attributes)
            element.clear()


def load(dsn: str, raw_dir: Path, manifest_dir: Path | None = None) -> dict[str, Any]:
    """Replace schema `stackexchange` with the site dump. Returns the manifest."""
    started = time.monotonic()
    archive = fetch(DATA_URL, raw_dir / f"{SITE}.7z", DATA_SHA256)
    ident = sql.Identifier(SCHEMA)
    with psycopg.connect(dsn) as conn:
        conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(ident))
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(ident))
        for table, (member, columns) in TABLES.items():
            name = sql.Identifier(SCHEMA, table)
            conn.execute(
                sql.SQL("CREATE TABLE {} ({}, PRIMARY KEY (id))").format(
                    name,
                    sql.SQL(", ").join(
                        sql.SQL("{} {}").format(sql.Identifier(snake(a)), sql.SQL(t))
                        for a, t in columns
                    ),
                )
            )
            # bsdtar (libarchive) reads 7z and ships with macOS; stream one file, no unpack.
            with subprocess.Popen(
                ["bsdtar", "-xOf", str(archive), member], stdout=subprocess.PIPE
            ) as proc:
                assert proc.stdout is not None
                with conn.cursor().copy(sql.SQL("COPY {} FROM STDIN").format(name)) as copy:
                    for values in rows(proc.stdout, [a for a, _ in columns]):
                        copy.write_row(values)
            if proc.returncode != 0:
                raise RuntimeError(f"bsdtar failed on {member} ({proc.returncode})")
        conn.commit()

        conn.autocommit = True  # VACUUM cannot run in a transaction
        counts = {}
        for table in TABLES:
            name = sql.Identifier(SCHEMA, table)
            conn.execute(sql.SQL("VACUUM ANALYZE {}").format(name))
            row = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(name)).fetchone()
            counts[table] = row[0] if row else 0
        size = schema_bytes(conn, SCHEMA)

    manifest = {
        "dataset": "stackexchange",
        "schema": SCHEMA,
        "site": SITE,
        "data_url": DATA_URL,
        "data_sha256": DATA_SHA256,
        "licence": "CC BY-SA 2.5/3.0/4.0 by post date; derivatives carry the same licence",
        "row_counts": counts,
        "bytes": size,
        "load_seconds": round(time.monotonic() - started, 1),
    }
    if manifest_dir is not None:
        manifest_dir.mkdir(parents=True, exist_ok=True)
        path = manifest_dir / "stackexchange.manifest.json"
        path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest
