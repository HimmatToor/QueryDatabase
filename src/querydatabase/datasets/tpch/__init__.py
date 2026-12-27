"""TPC-H: generate with DuckDB's tpch extension, load into the sandbox schema `tpch`.

The data falls under the TPC EULA, so it is generated locally and never committed.
Only a manifest (scale factor, row counts, versions) is written to data/.
"""

import json
import tempfile
import time
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path

import psycopg
from psycopg import sql

SCHEMA = "tpch"
TABLES = ("region", "nation", "part", "supplier", "partsupp", "customer", "orders", "lineitem")

# Spec relationships, as (table, column, ref_table, ref_column). Not declared as
# constraints: Postgres uses FK constraints in join estimates, which would change plans.
FOREIGN_KEYS = (
    ("nation", "n_regionkey", "region", "r_regionkey"),
    ("supplier", "s_nationkey", "nation", "n_nationkey"),
    ("customer", "c_nationkey", "nation", "n_nationkey"),
    ("partsupp", "ps_partkey", "part", "p_partkey"),
    ("partsupp", "ps_suppkey", "supplier", "s_suppkey"),
    ("orders", "o_custkey", "customer", "c_custkey"),
    ("lineitem", "l_orderkey", "orders", "o_orderkey"),
    ("lineitem", "l_partkey", "part", "p_partkey"),
    ("lineitem", "l_suppkey", "supplier", "s_suppkey"),
)
_PACKAGE = files(__package__)


def queries() -> dict[str, str]:
    """The 22 queries by id ("q01".."q22"), in Postgres syntax."""
    return {
        path.name.removesuffix(".sql"): path.read_text()
        for path in sorted(_PACKAGE.joinpath("queries").iterdir(), key=lambda p: p.name)
        if path.name.endswith(".sql")
    }


def load(
    dsn: str, scale_factor: float, manifest_dir: Path | None = None, schema: str = SCHEMA
) -> dict[str, int]:
    """Replace `schema` with freshly generated data. Returns row counts per table."""
    import duckdb  # data group only; not needed to run the advisor

    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="tpch-") as tmp:
        duck = duckdb.connect()
        duck.execute("INSTALL tpch")
        duck.execute("LOAD tpch")
        duck.execute("CALL dbgen(sf = ?)", [scale_factor])
        for table in TABLES:
            duck.execute(f"COPY {table} TO '{Path(tmp) / table}.csv' (HEADER)")

        with psycopg.connect(dsn) as conn:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            conn.execute(sql.SQL("SET search_path = {}").format(sql.Identifier(schema)))
            conn.execute(_PACKAGE.joinpath("schema.sql").read_text())
            for table in TABLES:
                copy_sql = sql.SQL("COPY {} FROM STDIN (FORMAT csv, HEADER true)").format(
                    sql.Identifier(table)
                )
                with (
                    conn.cursor().copy(copy_sql) as copy,
                    (Path(tmp) / f"{table}.csv").open("rb") as source,
                ):
                    while chunk := source.read(1 << 20):
                        copy.write(chunk)
            conn.execute(_PACKAGE.joinpath("keys.sql").read_text())
            conn.commit()

            conn.autocommit = True  # VACUUM cannot run in a transaction
            counts = {}
            for table in TABLES:
                ident = sql.Identifier(table)
                conn.execute(sql.SQL("VACUUM ANALYZE {}").format(ident))
                row = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(ident)).fetchone()
                counts[table] = row[0] if row else 0

    if manifest_dir is not None:
        manifest_dir.mkdir(parents=True, exist_ok=True)
        manifest = {
            "dataset": "tpch",
            "schema": schema,
            "scale_factor": scale_factor,
            "generator": f"duckdb {duckdb.__version__} tpch extension",
            "row_counts": counts,
            "load_seconds": round(time.monotonic() - started, 1),
            "loaded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        path = manifest_dir / f"{schema}-sf{scale_factor:g}.manifest.json"
        path.write_text(json.dumps(manifest, indent=2) + "\n")
    return counts
