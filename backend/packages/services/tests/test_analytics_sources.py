"""Story 055-analytics-query-runner, AC3: ``sources.annotations(con, root)`` reads the published annotations.

Interface under test (agreed design):

- ``lang3s.services.domain.analytics.sources.annotations(con, root: Path)`` returns an Ibis table over the published
  Parquet files ``<root>/annotations/*/*.parquet`` read without Hive partitioning (story 057), so the table has only
  the snapshot columns and no ``job_id`` column, or ``None`` when no such files exist (missing root, missing
  ``annotations`` dir, only temporary files, or only unpublished ``_staging`` files).
- Story 057: jobs publish to ``annotations/job-N/``; snapshots published before it under ``annotations/job_id=N/`` are
  read the same way, still without a ``job_id`` column.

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
    """Write one Parquet file with the snapshot schema (it has no ``job_id`` column)."""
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
            columns["source"].append(None)
            i += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA), path)


def _populate(root: Path, jobs: dict[int, Spec] = JOBS, staging: dict[int, Spec] = STAGING) -> Path:
    for job_id, spec in jobs.items():
        _write_parquet(root / "annotations" / f"job-{job_id}" / "part.parquet", job_id, spec)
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


def _jobs_of(table: ir.Table) -> set[int]:
    """The job numbers baked into the fixture annotation ids (``j<job>-a<i>``)."""
    return {int(r["annotation_id"].split("-")[0][1:]) for r in _rows(table.select("annotation_id"))}


# --------------------------------------------------------------------------------------------------------------------
# Happy path: every published row, as an Ibis table with the snapshot columns only
# --------------------------------------------------------------------------------------------------------------------
def test_ac3_returns_an_ibis_table(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path))

    assert isinstance(table, ir.Table)


def test_ac3_table_has_snapshot_columns(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path))

    assert table is not None
    assert set(ANNOTATION_SCHEMA.names) <= set(table.columns)


def test_057_ac2_table_has_no_job_id_column(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path))

    assert table is not None
    assert "job_id" not in table.columns
    assert list(table.columns) == ANNOTATION_SCHEMA.names


def test_057_ac2_legacy_job_id_dirs_add_no_job_id_column(tmp_path: Path, con: Any):
    # DuckDB auto-detects Hive partitions from key=value directory names; the reader must turn that off.
    _write_parquet(tmp_path / "annotations" / "job_id=42" / "part.parquet", 42, [("entity", "X", None, 2)])

    table = annotations(con, tmp_path)

    assert table is not None
    assert "job_id" not in table.columns
    assert list(table.columns) == ANNOTATION_SCHEMA.names
    assert table.count().execute() == 2


def test_057_ac2_reads_without_hive_partitioning(tmp_path: Path, con: Any, monkeypatch: pytest.MonkeyPatch):
    calls: list[tuple[Any, dict[str, Any]]] = []
    real = type(con).read_parquet

    def spy(self: Any, path: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append((path, kwargs))
        return real(self, path, *args, **kwargs)

    monkeypatch.setattr(type(con), "read_parquet", spy)

    table = annotations(con, _populate(tmp_path))

    assert table is not None
    assert len(calls) == 1
    path, kwargs = calls[0]
    assert str(path) == str(tmp_path / "annotations" / "*" / "*.parquet")
    assert kwargs.get("hive_partitioning") is False


def test_ac3_table_contains_every_published_row(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path))

    assert table is not None
    assert table.count().execute() == 7


def test_ac3_rows_of_every_published_job_are_read(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path))

    assert table is not None
    assert _jobs_of(table) == {1, 2}


def test_ac3_row_values_are_read_from_parquet(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path, jobs={3: [("entity", "PERSON", None, 1)]}, staging={}))

    assert table is not None
    (row,) = _rows(table)
    assert row["type"] == "entity"
    assert row["value"] == "PERSON"
    assert row["mapping"] is None
    assert row["annotation_id"] == "j3-a0"


def test_ac3_reads_multiple_files_in_one_partition(tmp_path: Path, con: Any):
    _write_parquet(tmp_path / "annotations" / "job-1" / "part-0.parquet", 1, [("entity", "A", None, 2)])
    _write_parquet(tmp_path / "annotations" / "job-1" / "part-1.parquet", 1, [("entity", "B", None, 3)])

    table = annotations(con, tmp_path)

    assert table is not None
    assert table.count().execute() == 5


def test_ac3_unpublished_staging_files_are_excluded(tmp_path: Path, con: Any):
    table = annotations(con, _populate(tmp_path))

    assert table is not None
    assert 99 not in _jobs_of(table)
    assert table.count().execute() == 7


def test_ac3_temporary_files_next_to_published_ones_are_ignored(tmp_path: Path, con: Any):
    _populate(tmp_path, staging={})
    (tmp_path / "annotations" / "job-1" / ".abc.parquet.tmp").write_bytes(b"partial")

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
    job_dir = tmp_path / "annotations" / "job-1"
    job_dir.mkdir(parents=True)
    (job_dir / ".abc.parquet.tmp").write_bytes(b"partial")

    assert annotations(con, tmp_path) is None


def test_ac3_only_staged_files_returns_none(tmp_path: Path, con: Any):
    _populate(tmp_path, jobs={})
    assert annotations(con, tmp_path) is None


def test_ac3_parquet_outside_a_job_partition_is_not_published(tmp_path: Path, con: Any):
    # Only annotations/*/*.parquet is published; a stray file directly under annotations/ is not.
    _write_parquet(tmp_path / "annotations" / "stray.parquet", 1, [("entity", "X", None, 1)])
    assert annotations(con, tmp_path) is None
