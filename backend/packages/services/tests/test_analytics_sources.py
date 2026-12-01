"""Story 055-analytics-query-runner, AC3: ``sources.annotations(con, root)`` reads the published annotations.

Interface under test (agreed design):

- ``lang3s.services.domain.analytics.sources.annotations(con, root: Path)`` returns an Ibis table over the published
  Parquet files ``<root>/annotations/job_id=*/*.parquet`` (Hive partitioning, so it has a ``job_id`` column), or
  ``None`` when no such files exist (missing root, missing ``annotations`` dir, only temporary files, or only
  unpublished ``_staging`` files).

The tests open their own DuckDB connection; ``sources`` must not open one (AC2 is checked in test_analytics_runner).
No models, GPU, network or database are used.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import ibis
import ibis.expr.types as ir
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA
from lang3s.services.domain.analytics.sources import annotations

# (type, value, mapping, count) per job.
Spec = list[tuple[str | None, str | None, str | None, int]]
JOBS: dict[int, Spec] = {
    1: [("entity", "PERSON", "m1", 3), ("entity", "ORG", None, 2)],
    2: [("token", "the", None, 2)],
}
STAGING: dict[int, Spec] = {99: [("entity", "PERSON", "m1", 10)]}


def _write_parquet(path: Path, job_id: int, spec: Spec) -> None:
    """Write one Parquet file with the snapshot schema (no ``job_id`` column: it comes from the Hive partition)."""
    columns: dict[str, list[Any]] = {name: [] for name in ANNOTATION_SCHEMA.names}
    i = 0
    for type_, value, mapping, n in spec:
        for _ in range(n):
            columns["annotation_id"].append(f"j{job_id}-a{i}")
            columns["document_id"].append(f"j{job_id}-d{i % 2}")
            columns["sentence_id"].append(f"j{job_id}-s{i}")
            columns["type"].append(type_)
            columns["value"].append(value)
            columns["mapping"].append(mapping)
            columns["content"].append(f"content {i}")
            columns["normalized"].append(f"normalized {i}")
            columns["metadata_json"].append("{}")
            i += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA), path)


def _populate(root: Path, jobs: dict[int, Spec] = JOBS, staging: dict[int, Spec] = STAGING) -> Path:
    for job_id, spec in jobs.items():
        _write_parquet(root / "annotations" / f"job_id={job_id}" / "part.parquet", job_id, spec)
    for job_id, spec in staging.items():
        _write_parquet(root / "_staging" / f"job_id={job_id}" / "part.parquet", job_id, spec)
    return root


@pytest.fixture
def con() -> Iterator[Any]:
    backend = ibis.duckdb.connect()
    yield backend
    backend.disconnect()


def _rows(table: ir.Table) -> list[dict[str, Any]]:
    return table.to_pyarrow().to_pylist()


# --------------------------------------------------------------------------------------------------------------------
# Happy path: every published row, as an Ibis table with a job_id column from the partition
# --------------------------------------------------------------------------------------------------------------------
def test_ac3_returns_an_ibis_table(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path))

    assert isinstance(table, ir.Table)


def test_ac3_table_has_snapshot_columns_and_job_id(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path))

    assert table is not None
    assert set(ANNOTATION_SCHEMA.names) <= set(table.columns)
    assert "job_id" in table.columns


def test_ac3_table_contains_every_published_row(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path))

    assert table is not None
    assert table.count().execute() == 7


def test_ac3_job_id_comes_from_the_hive_partition(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path))

    assert table is not None
    per_job = {int(r["job_id"]): r["n"] for r in _rows(table.group_by("job_id").aggregate(n=table.count()))}
    assert per_job == {1: 5, 2: 2}


def test_ac3_job_id_is_an_integer_column(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path))

    assert table is not None
    assert table.schema()["job_id"].is_integer(), f"job_id must be an integer column, got {table.schema()['job_id']}"
    job_ids = [r["job_id"] for r in _rows(table.select("job_id").distinct().order_by("job_id"))]
    assert job_ids == [1, 2]
    assert all(type(job_id) is int for job_id in job_ids), "job_id values must be Python ints without casting"


def test_ac3_row_values_are_read_from_parquet(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path, jobs={3: [("entity", "PERSON", None, 1)]}, staging={}))

    assert table is not None
    (row,) = _rows(table)
    assert int(row["job_id"]) == 3
    assert row["type"] == "entity"
    assert row["value"] == "PERSON"
    assert row["mapping"] is None
    assert row["annotation_id"] == "j3-a0"


def test_ac3_reads_multiple_files_in_one_partition(tmp_path: Path, con: Any):
    _write_parquet(tmp_path / "annotations" / "job_id=1" / "part-0.parquet", 1, [("entity", "A", None, 2)])
    _write_parquet(tmp_path / "annotations" / "job_id=1" / "part-1.parquet", 1, [("entity", "B", None, 3)])

    table = annotations(con, tmp_path)

    assert table is not None
    assert table.count().execute() == 5


def test_ac3_unpublished_staging_files_are_excluded(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path))

    assert table is not None
    job_ids = {int(r["job_id"]) for r in _rows(table.select("job_id").distinct())}
    assert 99 not in job_ids
    assert job_ids == {1, 2}


def test_ac3_temporary_files_next_to_published_ones_are_ignored(tmp_path: Path, con: Any):
    _populate(tmp_path, staging={})
    (tmp_path / "annotations" / "job_id=1" / ".abc.parquet.tmp").write_bytes(b"partial")

    table = annotations(con, tmp_path)

    assert table is not None
    assert table.count().execute() == 7


# --------------------------------------------------------------------------------------------------------------------
# No published Parquet files -> None
# --------------------------------------------------------------------------------------------------------------------
def test_ac3_missing_root_returns_none(tmp_path: Path, con: Any):
    assert annotations(con, tmp_path / "missing") is None


def test_ac3_missing_annotations_dir_returns_none(tmp_path: Path, con: Any):
    assert annotations(con, tmp_path) is None


def test_ac3_empty_annotations_dir_returns_none(tmp_path: Path, con: Any):
    (tmp_path / "annotations").mkdir()
    assert annotations(con, tmp_path) is None


def test_ac3_partition_with_only_temporary_files_returns_none(tmp_path: Path, con: Any):
    job_dir = tmp_path / "annotations" / "job_id=1"
    job_dir.mkdir(parents=True)
    (job_dir / ".abc.parquet.tmp").write_bytes(b"partial")

    assert annotations(con, tmp_path) is None


def test_ac3_only_staged_files_returns_none(tmp_path: Path, con: Any):
    _populate(tmp_path, jobs={})
    assert annotations(con, tmp_path) is None


def test_ac3_parquet_outside_a_job_partition_is_not_published(tmp_path: Path, con: Any):
    # Only annotations/job_id=*/*.parquet is published; a stray file directly under annotations/ is not.
    _write_parquet(tmp_path / "annotations" / "stray.parquet", 1, [("entity", "X", None, 1)])
    assert annotations(con, tmp_path) is None
