"""Downloads of third-party datasets into data/raw/ (never committed), checked by SHA-256."""

import hashlib
import shutil
import urllib.request
from pathlib import Path

import psycopg


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(url: str, dest: Path, expected_sha256: str | None = None) -> Path:
    """Download `url` to `dest` unless it is already there, then check its hash."""
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        partial = dest.with_suffix(dest.suffix + ".part")
        with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as out:
            shutil.copyfileobj(response, out, 1 << 20)
        partial.rename(dest)
    if expected_sha256 is not None and (actual := sha256(dest)) != expected_sha256:
        raise ValueError(f"{dest}: sha256 {actual} does not match {expected_sha256}")
    return dest


def schema_bytes(conn: psycopg.Connection, schema: str) -> int:
    """On-disk size of a schema's tables, including their indexes and TOAST."""
    row = conn.execute(
        "SELECT sum(pg_total_relation_size(c.oid)) FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s AND c.relkind = 'r'",
        (schema,),
    ).fetchone()
    return int(row[0]) if row and row[0] else 0
