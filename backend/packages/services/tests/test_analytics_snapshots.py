"""Story 050-annotation-parquet-snapshots: completed annotation jobs publish their annotations as Parquet files.

Interface under test (agreed design), module ``lang3s.services.domain.analytics.snapshots``:

- ``write_batch_snapshot(root, job_id, docs) -> Path | None`` writes ``root/_staging/job_id=<job_id>/<uuid>.parquet``
  with one row per annotation of every doc. Columns (all pyarrow ``string``): ``annotation_id``, ``document_id``,
  ``sentence_id``, ``type``, ``value``, ``mapping``, ``content`` (coref content), ``normalized`` (coref normalized)
  and ``metadata_json`` (``json.dumps`` of the annotation's metadata). No docs -> returns ``None``, writes nothing.
- ``publish_job_snapshot(root, job_id) -> Path | None`` moves ``root/_staging/job_id=N`` to
  ``root/<gen>/annotations/job-N`` (story 057: published snapshots are no longer Hive-partitioned by job; story 058:
  ``annotations/`` lives in the current generation, ``gen-0001`` for a fresh root) with a single ``os.rename``. No
  staged files -> returns ``None`` and creates no ``annotations/job-N`` directory. The staging directory name is
  unchanged.

Every test uses ``tmp_path`` as ``analytics_data_dir``. Documents are built by hand (no models, GPU or network).
"""

import json
import os
import uuid
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from lang3s.nlp.schema import Document
from lang3s.nlp.schema.metadata import Metadata
from lang3s.services.domain.analytics import snapshots

COLUMNS = [
    "annotation_id",
    "document_id",
    "sentence_id",
    "type",
    "value",
    "mapping",
    "content",
    "normalized",
    "metadata_json",
    "source",
]


def _doc(doc_id: str) -> Document:
    """A two-sentence document with tokens, two entities and a coreference link from "She" to "Alice"."""
    doc = Document.create_text_document(
        document_id=doc_id, document_title=doc_id, text_content="Alice met Bob. She smiled."
    )
    text = doc.text
    text.add_annotation(
        start=0, end=4, type_="sentence", value="sentence", content="Alice met Bob.", source="t", sentence_index=0
    )
    text.add_annotation(
        start=4, end=7, type_="sentence", value="sentence", content="She smiled.", source="t", sentence_index=1
    )
    for i, (tok, sent) in enumerate(
        [("Alice", 0), ("met", 0), ("Bob", 0), (".", 0), ("She", 1), ("smiled", 1), (".", 1)]
    ):
        text.add_annotation(
            start=i,
            end=i + 1,
            type_="token",
            value=tok,
            content=tok,
            source="t",
            sentence_index=sent,
            metadata_json={"lemma": tok.lower()},
        )
    alice = text.add_annotation(
        start=0, end=1, type_="entity", value="PERSON", content="Alice", source="t", sentence_index=0
    )
    text.add_annotation(
        start=4,
        end=5,
        type_="entity",
        value="PERSON",
        content="She",
        source="t",
        sentence_index=1,
        metadata_json={Metadata.COREF: alice.id, "score": 0.9},
    )
    return doc


def _expected_rows(docs: list[Document]) -> list[dict[str, Any]]:
    """The row each annotation should produce, mirroring the old analytics payload."""
    rows: list[dict[str, Any]] = []
    for doc in docs:
        for a in doc.text.annotations:
            rows.append(
                {
                    "annotation_id": a.id,
                    "document_id": a.document_id,
                    "sentence_id": a.sentence.id,
                    "type": a.type_,
                    "value": a.value,
                    "mapping": a.mapping,
                    "content": a.coref.content,
                    "normalized": a.coref.normalized,
                    "metadata_json": json.dumps(a.metadata_json),
                    "source": a.source,
                }
            )
    return rows


def _staging_dir(root: Path, job_id: int) -> Path:
    return root / "_staging" / f"job_id={job_id}"


def _published_dir(root: Path, job_id: int) -> Path:
    """Story 058: a fresh root (no ``CURRENT``) publishes into the first generation, ``gen-0001``."""
    return root / "gen-0001" / "annotations" / f"job-{job_id}"


def _set_current_gen_0001(root: Path) -> None:
    """Give ``root`` a valid ``CURRENT`` so publishing does no first-generation setup or legacy migration."""
    (root / "gen-0001").mkdir(parents=True, exist_ok=True)
    (root / "CURRENT").write_text("gen-0001\n")


def _legacy_published_dir(root: Path, job_id: int) -> Path:
    """Where jobs were published before story 057 (Hive-partitioned by job)."""
    return root / "annotations" / f"job_id={job_id}"


def _files_under(path: Path) -> list[Path]:
    return [p for p in path.rglob("*") if p.is_file()] if path.exists() else []


def _annotation_files(path: Path) -> list[Path]:
    """The annotation batch files directly in ``path``.

    Story 076: a batch also writes ``documents/`` and ``sentences/`` files below the job directory.
    """
    return [p for p in path.iterdir() if p.is_file()] if path.exists() else []


# --------------------------------------------------------------------------------------------------------------------
# AC2: one Parquet file per saved batch in _staging/job_id=N/
# --------------------------------------------------------------------------------------------------------------------


def test_ac2_write_batch_snapshot_writes_one_uuid_named_parquet_file_in_staging(tmp_path: Path):
    docs = [_doc("d1"), _doc("d2")]

    path = snapshots.write_batch_snapshot(tmp_path, 42, docs)

    assert path is not None
    path = Path(path)
    assert path.parent == _staging_dir(tmp_path, 42)
    assert path.suffix == ".parquet"
    uuid.UUID(path.stem)  # raises ValueError if the name is not a UUID
    assert _annotation_files(_staging_dir(tmp_path, 42)) == [path]
    assert all(_staging_dir(tmp_path, 42) in p.parents for p in _files_under(tmp_path))


def test_ac2_snapshot_has_one_row_per_annotation_with_string_columns(tmp_path: Path):
    docs = [_doc("d1"), _doc("d2")]

    path = snapshots.write_batch_snapshot(tmp_path, 42, docs)
    assert path is not None
    table = pq.read_table(path)

    assert table.column_names == COLUMNS
    for name in COLUMNS:
        assert table.schema.field(name).type == pa.string(), name
    assert table.num_rows == sum(len(d.text.annotations) for d in docs) == 2 * 11


def test_ac2_snapshot_row_values_match_each_annotation(tmp_path: Path):
    docs = [_doc("d1"), _doc("d2")]

    path = snapshots.write_batch_snapshot(tmp_path, 42, docs)
    assert path is not None
    rows = pq.read_table(path).to_pylist()

    expected = _expected_rows(docs)
    key = lambda r: r["annotation_id"]  # noqa: E731
    assert sorted(rows, key=key) == sorted(expected, key=key)


def test_ac2_snapshot_resolves_coreference_and_serializes_metadata_as_json(tmp_path: Path):
    doc = _doc("d1")
    she = next(a for a in doc.text.annotations if a.type_ == "entity" and a.content == "She")
    second_sentence = doc.text.sentences[1]

    path = snapshots.write_batch_snapshot(tmp_path, 7, [doc])
    assert path is not None
    rows = {r["annotation_id"]: r for r in pq.read_table(path).to_pylist()}

    row = rows[she.id]
    assert row["document_id"] == "d1"
    assert row["sentence_id"] == second_sentence.id
    assert row["type"] == "entity"
    assert row["value"] == "PERSON"
    # TextAnnotation.mapping is lowercased (commit 6516c3f); value keeps its case.
    assert row["mapping"] == "entity:person"
    assert row["content"] == "Alice"
    assert row["normalized"] == "ALICE"
    assert json.loads(row["metadata_json"]) == {Metadata.COREF: she.metadata_json[Metadata.COREF], "score": 0.9}


def test_ac2_annotation_without_metadata_stores_empty_json_object(tmp_path: Path):
    doc = _doc("d1")
    sentence = doc.text.sentences[0]

    path = snapshots.write_batch_snapshot(tmp_path, 7, [doc])
    assert path is not None
    rows = {r["annotation_id"]: r for r in pq.read_table(path).to_pylist()}

    assert json.loads(rows[sentence.id]["metadata_json"]) == {}
    assert rows[sentence.id]["sentence_id"] == sentence.id


def test_ac2_two_batches_for_the_same_job_create_two_distinct_files(tmp_path: Path):
    first = snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1")])
    second = snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d2")])

    assert first is not None and second is not None
    assert Path(first) != Path(second)
    assert sorted(_annotation_files(_staging_dir(tmp_path, 42))) == sorted([Path(first), Path(second)])


def test_repeating_a_batch_replaces_its_files_instead_of_adding_rows(tmp_path: Path):
    """Story 195: after a restart, a batch is written again under the same batch ID."""
    other = snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d3")], batch_id="other-batch")
    docs = [_doc("d1"), _doc("d2")]
    first = snapshots.write_batch_snapshot(tmp_path, 42, docs, batch_id="batch-1")
    files = sorted(_files_under(tmp_path))
    contents = [pq.read_table(path).to_pylist() for path in files]

    second = snapshots.write_batch_snapshot(tmp_path, 42, docs, batch_id="batch-1")

    assert first is not None and first == second != other
    assert sorted(_files_under(tmp_path)) == files
    assert [pq.read_table(path).to_pylist() for path in files] == contents


def test_ac2_batches_for_different_jobs_go_to_their_own_staging_dirs(tmp_path: Path):
    a = snapshots.write_batch_snapshot(tmp_path, 1, [_doc("d1")])
    b = snapshots.write_batch_snapshot(tmp_path, 2, [_doc("d2")])

    assert a is not None and b is not None
    assert Path(a).parent == _staging_dir(tmp_path, 1)
    assert Path(b).parent == _staging_dir(tmp_path, 2)


def test_ac2_no_docs_writes_nothing(tmp_path: Path):
    assert snapshots.write_batch_snapshot(tmp_path, 42, []) is None
    assert _files_under(tmp_path) == []
    assert not _staging_dir(tmp_path, 42).exists()


def test_ac2_snapshot_is_not_visible_under_annotations_before_publish(tmp_path: Path):
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1")])

    assert _files_under(tmp_path / "annotations") == []
    assert not _published_dir(tmp_path, 42).exists()


@pytest.mark.parametrize("failing", ["write_table", "replace"])
def test_ac2_failed_write_leaves_no_parquet_or_tmp_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str):
    def boom(*args: Any, **kwargs: Any) -> None:
        raise OSError("disk full")

    if failing == "write_table":
        monkeypatch.setattr(snapshots.pq, "write_table", boom)
    else:
        monkeypatch.setattr(snapshots.os, "replace", boom)

    with pytest.raises(OSError, match="disk full"):
        snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1")])

    staging = _staging_dir(tmp_path, 42)
    leftovers = [p for p in _files_under(staging) if p.name.endswith((".parquet", ".tmp"))]
    assert leftovers == []
    assert not _published_dir(tmp_path, 42).exists()


# --------------------------------------------------------------------------------------------------------------------
# AC4: publishing moves the staging dir with one rename
# --------------------------------------------------------------------------------------------------------------------


def test_ac4_publish_moves_staging_dir_to_annotations(tmp_path: Path):
    first = snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1")])
    second = snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d2")])
    assert first is not None and second is not None
    names = sorted([Path(first).name, Path(second).name])
    assert _files_under(tmp_path / "annotations") == []

    dest = snapshots.publish_job_snapshot(tmp_path, 42)

    assert dest is not None
    assert Path(dest) == _published_dir(tmp_path, 42)
    assert Path(dest) == tmp_path / "gen-0001" / "annotations" / "job-42"
    assert sorted(p.name for p in _annotation_files(_published_dir(tmp_path, 42))) == names
    assert not _staging_dir(tmp_path, 42).exists()
    assert not _legacy_published_dir(tmp_path, 42).exists()
    assert not (tmp_path / "gen-0001" / "annotations" / "job_id=42").exists()
    assert [p.name for p in (tmp_path / "gen-0001" / "annotations").iterdir()] == ["job-42"]


def test_ac4_publish_uses_a_single_directory_rename(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _set_current_gen_0001(tmp_path)
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1")])
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d2")])
    calls: list[tuple[Any, Any]] = []
    real_rename = os.rename

    def recording_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        calls.append((src, dst))
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(snapshots.os, "rename", recording_rename)

    snapshots.publish_job_snapshot(tmp_path, 42)

    assert len(calls) == 1
    src, dst = calls[0]
    assert Path(src) == _staging_dir(tmp_path, 42)
    assert Path(dst) == _published_dir(tmp_path, 42)


def test_ac4_publish_leaves_other_jobs_staged(tmp_path: Path):
    snapshots.write_batch_snapshot(tmp_path, 1, [_doc("d1")])
    snapshots.write_batch_snapshot(tmp_path, 2, [_doc("d2")])

    snapshots.publish_job_snapshot(tmp_path, 1)

    assert _published_dir(tmp_path, 1).is_dir()
    assert not _published_dir(tmp_path, 2).exists()
    assert len(_annotation_files(_staging_dir(tmp_path, 2))) == 1


def test_ac4_published_rows_are_unchanged(tmp_path: Path):
    docs = [_doc("d1")]
    snapshots.write_batch_snapshot(tmp_path, 42, docs)

    snapshots.publish_job_snapshot(tmp_path, 42)

    (published,) = _annotation_files(_published_dir(tmp_path, 42))
    key = lambda r: r["annotation_id"]  # noqa: E731
    assert sorted(pq.read_table(published).to_pylist(), key=key) == sorted(_expected_rows(docs), key=key)


def test_ac4_publish_onto_existing_destination_raises_and_keeps_both(tmp_path: Path):
    snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d1")])
    snapshots.publish_job_snapshot(tmp_path, 42)
    published = {p: p.read_bytes() for p in _files_under(_published_dir(tmp_path, 42))}
    assert len(_annotation_files(_published_dir(tmp_path, 42))) == 1
    staged = snapshots.write_batch_snapshot(tmp_path, 42, [_doc("d2")])
    assert staged is not None

    with pytest.raises(OSError):
        snapshots.publish_job_snapshot(tmp_path, 42)

    assert {p: p.read_bytes() for p in _files_under(_published_dir(tmp_path, 42))} == published
    assert not (_published_dir(tmp_path, 42) / "job_id=42").exists()
    assert _annotation_files(_staging_dir(tmp_path, 42)) == [Path(staged)]


# --------------------------------------------------------------------------------------------------------------------
# AC5: a job with no staged files creates nothing under annotations/
# --------------------------------------------------------------------------------------------------------------------


def test_ac5_publish_without_staging_dir_creates_no_job_dir(tmp_path: Path):
    assert snapshots.publish_job_snapshot(tmp_path, 42) is None
    assert not _published_dir(tmp_path, 42).exists()
    assert _files_under(tmp_path / "annotations") == []


def test_ac5_publish_with_empty_staging_dir_creates_no_job_dir(tmp_path: Path):
    _staging_dir(tmp_path, 42).mkdir(parents=True)

    assert snapshots.publish_job_snapshot(tmp_path, 42) is None
    assert not _published_dir(tmp_path, 42).exists()


def test_ac5_job_whose_batches_were_all_empty_publishes_nothing(tmp_path: Path):
    snapshots.write_batch_snapshot(tmp_path, 42, [])

    assert snapshots.publish_job_snapshot(tmp_path, 42) is None
    assert not _published_dir(tmp_path, 42).exists()


def test_ac5_staging_with_only_leftover_tmp_file_publishes_nothing(tmp_path: Path):
    staging = _staging_dir(tmp_path, 42)
    staging.mkdir(parents=True)
    (staging / ".abc.parquet.tmp").write_bytes(b"partial")

    assert snapshots.publish_job_snapshot(tmp_path, 42) is None
    assert not _published_dir(tmp_path, 42).exists()


# --------------------------------------------------------------------------------------------------------------------
# AC7 / story 057 AC2: DuckDB reads every completed job's annotations from annotations/*/*.parquet without Hive
# partitioning
# --------------------------------------------------------------------------------------------------------------------


def test_ac7_duckdb_counts_only_published_annotations_without_job_id_column(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import duckdb  # imported here so the other tests in this module don't depend on it

    job1 = [_doc("a1"), _doc("a2")]
    job2 = [_doc("b1")]
    staged_only = [_doc("c1")]
    snapshots.write_batch_snapshot(tmp_path, 1, job1[:1])
    snapshots.write_batch_snapshot(tmp_path, 1, job1[1:])
    snapshots.write_batch_snapshot(tmp_path, 2, job2)
    snapshots.write_batch_snapshot(tmp_path, 3, staged_only)
    snapshots.publish_job_snapshot(tmp_path, 1)
    snapshots.publish_job_snapshot(tmp_path, 2)

    def count(docs: list[Document]) -> int:
        return sum(len(d.text.annotations) for d in docs)

    monkeypatch.chdir(tmp_path)
    con = duckdb.connect()
    try:
        total = con.execute(
            "SELECT count(*) FROM read_parquet('gen-0001/annotations/*/*.parquet', hive_partitioning = false)"
        ).fetchone()
        columns = [
            row[0]
            for row in con.execute(
                "DESCRIBE SELECT * FROM read_parquet('gen-0001/annotations/*/*.parquet', hive_partitioning = false)"
            ).fetchall()
        ]
    finally:
        con.close()

    assert total is not None
    assert total[0] == count(job1) + count(job2)
    assert columns == COLUMNS
    assert sorted(p.name for p in (tmp_path / "gen-0001" / "annotations").iterdir()) == ["job-1", "job-2"]
