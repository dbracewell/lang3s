"""Parquet snapshots of annotation jobs for the analytics service.

Each saved annotation batch is written to ``<root>/_staging/job_id=N/<uuid>.parquet``. When the job completes, its
staging directory is moved with a single rename to ``<root>/annotations/job-N/``, so readers of ``annotations/`` only
ever see whole, finished jobs. Published snapshots are not Hive-partitioned: readers treat every directory under
``annotations/`` as part of one corpus, including ``annotations/job_id=N/`` directories published before this layout.
"""

import json
import os
import uuid
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from lang3s.nlp.schema import Document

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
    ]
)
"""Columns of every annotation snapshot file, in order."""


def _staging_dir(root: Path, job_id: int) -> Path:
    return root / "_staging" / f"job_id={job_id}"


def _published_dir(root: Path, job_id: int) -> Path:
    return root / "annotations" / f"job-{job_id}"


def write_batch_snapshot(root: Path, job_id: int, docs: list[Document]) -> Path | None:
    """Write one Parquet file with a row per annotation of ``docs`` to the job's staging directory.

    The file is written under a temporary name and renamed into place, so a crash never leaves a partial
    ``.parquet`` file behind.

    Args:
        root: The analytics data directory.
        job_id: The annotation job the documents belong to.
        docs: The documents saved by the batch.

    Returns:
        The path of the new file, or ``None`` when there are no annotations to write (nothing is created).
    """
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
    if not columns["annotation_id"]:
        return None

    table = pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA)
    staging = _staging_dir(root, job_id)
    staging.mkdir(parents=True, exist_ok=True)
    file_id = uuid.uuid4()
    path = staging / f"{file_id}.parquet"
    tmp_path = staging / f".{file_id}.parquet.tmp"
    try:
        pq.write_table(table, tmp_path)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return path


def publish_job_snapshot(root: Path, job_id: int) -> Path | None:
    """Move the job's staging directory to ``annotations/job-N/`` with a single directory rename.

    Args:
        root: The analytics data directory.
        job_id: The completed annotation job.

    Returns:
        The published directory, or ``None`` when the job has no staged Parquet files (nothing is created).

    Raises:
        OSError: If ``annotations/job-N/`` already exists and is not empty. The move is deliberately a single
            ``os.rename`` rather than ``shutil.move``, which would nest the staging directory inside an existing
            destination.
    """
    staging = _staging_dir(root, job_id)
    if not staging.is_dir() or not any(staging.glob("*.parquet")):
        return None
    dest = _published_dir(root, job_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.rename(staging, dest)
    return dest
