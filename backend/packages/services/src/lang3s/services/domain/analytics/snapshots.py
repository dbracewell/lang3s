"""Parquet snapshots of annotation jobs for the analytics service.

Each saved annotation batch is written to ``<root>/_staging/job_id=N/<uuid>.parquet`` (one row per annotation), with
one row per document in ``_staging/job_id=N/documents/<uuid>.parquet`` and one row per sentence in
``_staging/job_id=N/sentences/<uuid>.parquet``. When the job completes, its staging directory is moved with a single
rename to ``<root>/<gen>/annotations/job-N/``, where ``<gen>`` is the current snapshot generation named by
``<root>/CURRENT`` (see ``generations``), so readers only ever see whole, finished jobs, with their annotation, document
and sentence rows together. Published snapshots are not Hive-partitioned: readers treat every directory under
``<gen>/annotations/`` as part of one corpus, including ``job_id=N/`` directories published before story 057.
Generations published before story 076 have no ``documents/`` or ``sentences/`` files until the next rebuild.

A root without ``CURRENT`` (the layout before generations, with ``annotations/`` at the root) is migrated by the next
publish: the root ``annotations/`` is renamed to ``gen-0001/annotations/`` and then ``CURRENT`` is written.
"""

import json
import os
import uuid
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from lang3s.nlp.schema import Document

from . import generations

FIRST_GENERATION = "gen-0001"
"""The generation that a root without ``CURRENT`` is migrated into on its first publish."""

ANNOTATION_SCHEMA = pa.schema(
    [
        pa.field("annotation_id", pa.string()),
        pa.field("document_id", pa.string()),
        pa.field("sentence_id", pa.string()),
        pa.field("type", pa.string()),
        pa.field("value", pa.string()),
        pa.field("mapping", pa.string()),
        pa.field("content", pa.string()),
        pa.field("normalized", pa.string()),
        pa.field("metadata_json", pa.string()),
        pa.field("source", pa.string()),
    ]
)
"""Columns of every annotation snapshot file, in order."""

DOCUMENT_SCHEMA = pa.schema(
    [
        pa.field("document_id", pa.string()),
        pa.field("metadata_json", pa.string()),
    ]
)
"""Columns of every document snapshot file (``documents/``), in order."""

SENTENCE_SCHEMA = pa.schema(
    [
        pa.field("document_id", pa.string()),
        pa.field("sentence_id", pa.string()),
        pa.field("metadata_json", pa.string()),
    ]
)
"""Columns of every sentence snapshot file (``sentences/``), in order. ``sentence_id`` is the sentence annotation id."""


def _staging_dir(root: Path, job_id: int) -> Path:
    return root / "_staging" / f"job_id={job_id}"


def write_batch_snapshot(root: Path, job_id: int, docs: list[Document]) -> Path | None:
    """Write one Parquet file with a row per annotation of ``docs`` to the job's staging directory.

    One row per document is also written to ``documents/<uuid>.parquet`` and one row per sentence annotation to
    ``sentences/<uuid>.parquet`` below the staging directory, each only when it has rows. A document without
    annotations still gets a document row.

    Every file is written under a temporary name and renamed into place, so a crash never leaves a partial
    ``.parquet`` file behind. All tables are built before any file is written, and if writing one file fails, the
    files already written by this call are deleted, so a failed batch leaves nothing in staging.

    Args:
        root: The analytics data directory.
        job_id: The annotation job the documents belong to.
        docs: The documents saved by the batch.

    Returns:
        The path of the new annotation file, or ``None`` when there are no annotations to write (no annotation file is
        created).
    """
    staging = _staging_dir(root, job_id)
    document_rows = [{"document_id": doc.id, "metadata_json": json.dumps(doc.metadata_json)} for doc in docs]
    sentence_rows = [
        {"document_id": doc.id, "sentence_id": sentence.id, "metadata_json": json.dumps(sentence.metadata_json)}
        for doc in docs
        for sentence in doc.text.sentences
    ]
    columns: dict[str, list[str]] = {name: [] for name in ANNOTATION_SCHEMA.names}
    for doc in docs:
        for annotation in doc.text.annotations:
            coref = annotation.coref
            columns["annotation_id"].append(annotation.id)
            columns["document_id"].append(annotation.document_id)
            columns["sentence_id"].append(annotation.sentence.id)
            columns["type"].append(annotation.type_)
            columns["value"].append(annotation.value)
            columns["mapping"].append(annotation.mapping)
            columns["content"].append(coref.content)
            columns["normalized"].append(coref.normalized)
            columns["metadata_json"].append(json.dumps(annotation.metadata_json))
            columns["source"].append(annotation.source)

    annotation_table = pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA) if columns["annotation_id"] else None
    tables: list[tuple[Path, pa.Table]] = []
    if document_rows:
        tables.append(
            (staging / generations.DOCUMENTS_DIR, pa.Table.from_pylist(document_rows, schema=DOCUMENT_SCHEMA))
        )
    if sentence_rows:
        tables.append(
            (staging / generations.SENTENCES_DIR, pa.Table.from_pylist(sentence_rows, schema=SENTENCE_SCHEMA))
        )

    written: list[Path] = []
    try:
        for directory, table in tables:
            written.append(write_annotation_file(directory, table))
        if annotation_table is None:
            return None
        return write_annotation_file(staging, annotation_table)
    except BaseException:
        for path in written:
            path.unlink(missing_ok=True)
        raise


def write_annotation_file(directory: Path, table: pa.Table) -> Path:
    """Write ``table`` to a new ``<directory>/<uuid>.parquet``, creating ``directory`` if needed.

    The file is written under a temporary name and renamed into place, so a crash never leaves a partial
    ``.parquet`` file behind.

    Returns:
        The path of the new file.
    """
    directory.mkdir(parents=True, exist_ok=True)
    file_id = uuid.uuid4()
    path = directory / f"{file_id}.parquet"
    tmp_path = directory / f".{file_id}.parquet.tmp"
    try:
        pq.write_table(table, tmp_path)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return path


def _publish_generation_dir(root: Path) -> Path:
    """Return the current generation's directory, migrating a root without ``CURRENT`` into ``gen-0001`` first.

    Raises:
        ValueError: If ``CURRENT`` is invalid or names a missing generation directory.
    """
    if (root / generations.CURRENT_FILE).exists():
        annotations_dir = generations.current_annotations_dir(root)
        if annotations_dir is None:
            raise ValueError(f"analytics {generations.CURRENT_FILE} in {root} does not name a generation")
        return annotations_dir.parent
    return migrate_legacy_root(root)


def migrate_legacy_root(root: Path) -> Path:
    """Move a root without ``CURRENT`` into ``gen-0001`` and return that generation's directory.

    The root ``annotations/`` (if any) is renamed to ``gen-0001/annotations/``, then ``CURRENT`` is written to name
    ``gen-0001``.
    """
    generation = root / FIRST_GENERATION
    generation.mkdir(parents=True, exist_ok=True)
    legacy = root / "annotations"
    if legacy.is_dir():
        os.rename(legacy, generation / "annotations")
    generations.write_current(root, FIRST_GENERATION)
    return generation


def publish_job_snapshot(root: Path, job_id: int) -> Path | None:
    """Move the job's staging directory to ``<gen>/annotations/job-N/`` with a single directory rename.

    The rename carries the job's annotation, document and sentence files together, so a reader sees all or none.

    ``<gen>`` is the generation named by ``CURRENT``. When there is no ``CURRENT``, the root ``annotations/`` (if any)
    is first renamed to ``gen-0001/annotations/`` and then ``CURRENT`` is written to name ``gen-0001``.

    Args:
        root: The analytics data directory.
        job_id: The completed annotation job.

    Returns:
        The published directory, or ``None`` when the job has no staged Parquet files, at its top level or in
        ``documents/`` or ``sentences/`` (nothing is created).

    Raises:
        ValueError: If ``CURRENT`` is invalid or names a missing generation directory. Staging is left intact.
        OSError: If ``<gen>/annotations/job-N/`` already exists and is not empty. The move is deliberately a single
            ``os.rename`` rather than ``shutil.move``, which would nest the staging directory inside an existing
            destination.
    """
    staging = _staging_dir(root, job_id)
    if not staging.is_dir() or not any(staging.rglob("*.parquet")):
        return None
    dest = _publish_generation_dir(root) / "annotations" / f"job-{job_id}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.rename(staging, dest)
    return dest
