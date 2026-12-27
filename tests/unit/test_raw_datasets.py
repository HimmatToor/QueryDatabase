import io
import tarfile
from pathlib import Path

import pytest

from querydatabase.datasets import job, raw, stackexchange


def test_snake_case_columns() -> None:
    assert stackexchange.snake("OwnerUserId") == "owner_user_id"
    assert stackexchange.snake("Id") == "id"
    for table, column, ref_table, _ in stackexchange.FOREIGN_KEYS:
        assert {table, ref_table} <= set(stackexchange.TABLES)
        assert column in {stackexchange.snake(a) for a, _ in stackexchange.TABLES[table][1]}


def test_xml_rows_fill_missing_attributes_with_null() -> None:
    xml = b'<?xml version="1.0"?><posts><row Id="1" Score="5" /><row Id="2" /></posts>'
    assert list(stackexchange.rows(io.BytesIO(xml), ["Id", "Score"])) == [
        ("1", "5"),
        ("2", None),
    ]


def test_job_workload_orders_queries_and_strips_semicolons(tmp_path: Path) -> None:
    archive = tmp_path / f"join-order-benchmark-{job.QUERIES_COMMIT[:12]}.tgz"
    with tarfile.open(archive, "w:gz") as tar:
        for name, text in [("10a.sql", "SELECT 10;\n"), ("2b.sql", "SELECT 2;"), ("2a.sql", "x")]:
            info = tarfile.TarInfo(f"join-order-benchmark-x/{name}")
            info.size = len(text)
            tar.addfile(info, io.BytesIO(text.encode()))
    workload = job.workload(tmp_path)
    assert [q.query_id for q in workload] == ["job-2a", "job-2b", "job-10a"]
    assert workload[2].sql == "SELECT 10" and workload[2].shape == "job"


def test_fetch_rejects_a_file_with_the_wrong_hash(tmp_path: Path) -> None:
    path = tmp_path / "data.bin"
    path.write_bytes(b"abc")
    sha = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert raw.fetch("https://unused.invalid/", path, sha) == path
    with pytest.raises(ValueError):
        raw.fetch("https://unused.invalid/", path, "0" * 64)
