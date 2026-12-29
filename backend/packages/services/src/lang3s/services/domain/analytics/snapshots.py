"""Parquet snapshots of annotation jobs for the analytics service.

Each saved annotation batch is written to ``<root>/_staging/job_id=N/<batch>.parquet`` (one row per annotation), with
one row per document in ``_staging/job_id=N/documents/<batch>.parquet`` and one row per sentence in
``_staging/job_id=N/sentences/<batch>.parquet``. When the job completes, its staging directory is moved with a single
rename to ``<root>/<gen>/annotations/job-N/``, where ``<gen>`` is the current snapshot generation named by
``<root>/CURRENT`` (see ``generations``), so readers only ever see whole, finished jobs, with their annotation, document
and sentence rows together. Published snapshots are not Hive-partitioned: readers treat every directory under
``<gen>/annotations/`` as part of one corpus, including ``job_id=N/`` directories published before story 057.
Generations published before story 076 have no ``documents/`` or ``sentences/`` files until the next rebuild.

Sentence topics change for the whole corpus at each topic finalization, so each generation holds one corpus-wide
``<gen>/topics`` entry instead of rows per job: a symlink to a ``<gen>/.topics-<uuid>/`` directory of
``SENTENCE_TOPIC_SCHEMA`` files, replaced as a whole by ``replace_topics_dir`` (the directory linked before is kept
until the next replace, so running queries keep their files). A rebuild links ``topics`` to a visible
``<gen>/topics-<uuid>/`` instead, so a fresh generation holds no hidden entries.

A root without ``CURRENT`` (the layout before generations, with ``annotations/`` at the root) is migrated by the next
publish: the root ``annotations/`` is renamed to ``gen-0001/annotations/`` and then ``CURRENT`` is written.
"""

import json
import os
import re
import shutil
import uuid
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from lang3s.core import get_logger
from lang3s.nlp.schema import Document

from . import generations

logger = get_logger(__name__)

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

SENTENCE_TOPIC_SCHEMA = pa.schema(
    [
        pa.field("document_id", pa.string()),
        pa.field("sentence_id", pa.string()),
        pa.field("topic_id", pa.int64()),
        pa.field("topic_name", pa.string()),
    ]
)
"""Columns of every sentence topic file (``<gen>/topics/``), in order: one row per sentence and assigned topic."""

KB_ENTITY_SCHEMA = pa.schema(
    [
        pa.field("kb_entity_id", pa.int64()),
        pa.field("canonical_name", pa.string()),
        pa.field("ontology_path", pa.string()),
    ]
)
"""Columns of every KB entity snapshot file (``<gen>/kb/entities/``), in order."""

KB_MENTION_SCHEMA = pa.schema(
    [
        pa.field("annotation_id", pa.string()),
        pa.field("document_id", pa.string()),
        pa.field("sentence_id", pa.string()),
        pa.field("kb_entity_id", pa.int64()),
    ]
)
"""Columns of every KB mention snapshot file (``<gen>/kb/mentions/*/``), in order."""

_TOPICS_TARGET_PATTERN = re.compile(r"\.?topics-[0-9a-f]{32}")
"""Names of the directories a ``topics`` link may point to: ``.topics-<uuid>``, or ``topics-<uuid>`` from a rebuild."""

_KB_ENTITIES_TARGET_PATTERN = re.compile(r"\.?kb-entities-[0-9a-f]{32}")
"""Names of the directories a ``kb/entities`` link may point to."""

_KB_MENTIONS_TARGET_PATTERN = re.compile(r"\.?kb-mentions-[0-9a-f]{32}")
"""Names of the directories a ``kb/mentions`` link may point to."""


def _staging_dir(root: Path, job_id: int) -> Path:
    return root / "_staging" / f"job_id={job_id}"


def write_batch_snapshot(root: Path, job_id: int, docs: list[Document], *, batch_id: str | None = None) -> Path | None:
    """Write one Parquet file with a row per annotation of ``docs`` to the job's staging directory.

    One row per document is also written to ``documents/<batch>.parquet`` and one row per sentence annotation to
    ``sentences/<batch>.parquet`` below the staging directory, each only when it has rows. A document without
    annotations still gets a document row.

    Every file is written under a temporary name and renamed into place, so a crash never leaves a partial
    ``.parquet`` file behind. All tables are built before any file is written, and if writing one file fails, the
    files already written by this call are deleted, so a failed batch leaves nothing in staging.

    Args:
        root: The analytics data directory.
        job_id: The annotation job the documents belong to.
        docs: The documents saved by the batch.
        batch_id: Names the files, so that writing the same batch again replaces them. By default, a new name is used.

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
            written.append(write_annotation_file(directory, table, name=batch_id))
        if annotation_table is None:
            return None
        return write_annotation_file(staging, annotation_table, name=batch_id)
    except BaseException:
        for path in written:
            path.unlink(missing_ok=True)
        raise


def write_annotation_file(directory: Path, table: pa.Table, *, name: str | None = None) -> Path:
    """Write ``table`` to ``<directory>/<name>.parquet``, creating ``directory`` if needed.

    Without a ``name``, the file is new and named by a UUID. An existing file with the same name is replaced.

    The file is written under a temporary name and renamed into place, so a crash never leaves a partial
    ``.parquet`` file behind.

    Returns:
        The path of the file.
    """
    directory.mkdir(parents=True, exist_ok=True)
    file_id = name if name is not None else uuid.uuid4()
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


def new_topics_dir(generation: Path, *, hidden: bool = True) -> Path:
    """Create and return a new, empty ``<generation>/.topics-<uuid>/`` directory, or ``topics-<uuid>/`` when not
    ``hidden``."""
    directory = generation / f"{'.' if hidden else ''}{generations.TOPICS_DIR}-{uuid.uuid4().hex}"
    directory.mkdir()
    return directory


def write_topic_rows(directory: Path, rows: Sequence[Mapping[str, Any]]) -> Path | None:
    """Write ``rows`` (keyed by ``SENTENCE_TOPIC_SCHEMA.names``) to one new file in ``directory``.

    Returns:
        The new file, or ``None`` when ``rows`` is empty (nothing is written).
    """
    if not rows:
        return None
    return write_annotation_file(directory, pa.Table.from_pylist(list(rows), schema=SENTENCE_TOPIC_SCHEMA))


def link_topics_dir(generation: Path, target: Path) -> str | None:
    """Point ``<generation>/topics`` at ``target``, a topics directory in ``generation``, with one ``os.replace``.

    A temporary symlink to ``target`` is made in ``generation`` and renamed onto ``topics``, so readers see either the
    old or the new link.

    Returns:
        The name the link pointed to before, or ``None`` when there was no link.

    Raises:
        ValueError: If ``target`` is not directly in ``generation`` or its name is not ``.topics-<uuid>`` or
            ``topics-<uuid>``. Nothing is changed.
    """
    if target.parent != generation or not _TOPICS_TARGET_PATTERN.fullmatch(target.name):
        raise ValueError(f"{target} is not a topics directory of generation {generation.name}")
    link = generation / generations.TOPICS_DIR
    previous = os.readlink(link) if link.is_symlink() else None
    tmp_link = generation / f".{generations.TOPICS_DIR}-link-{uuid.uuid4().hex}.tmp"
    try:
        tmp_link.symlink_to(target.name, target_is_directory=True)
        os.replace(tmp_link, link)
    except BaseException:
        tmp_link.unlink(missing_ok=True)
        raise
    return previous


def swap_topics_dir(generation: Path, target: Path) -> None:
    """Link ``<generation>/topics`` to ``target`` (see ``link_topics_dir``), then delete the older topics directories.

    The directory linked before is kept, so a query that resolved the old link can still read its files; every other
    ``.topics-<uuid>`` or ``topics-<uuid>`` directory of ``generation`` is deleted (a failure is logged). Nothing
    outside ``generation`` is ever deleted.

    Raises:
        ValueError: As ``link_topics_dir``.
        OSError: If the link cannot be swapped. The ``topics`` link and every directory are left as they were.
    """
    previous = link_topics_dir(generation, target)
    keep = {target.name, previous}
    try:
        old = [p for p in generation.iterdir() if p.name not in keep and _TOPICS_TARGET_PATTERN.fullmatch(p.name)]
    except OSError:
        logger.exception("Failed to list the old analytics topics directories of %s", generation.name)
        return
    for path in old:
        try:
            shutil.rmtree(path)
        except OSError:
            logger.exception("Failed to delete the old analytics topics directory %s", path.name)


def discard_topics_dir(generation: Path, target: Path) -> None:
    """Delete the topics directory ``target`` unless ``<generation>/topics`` links to it. Errors are ignored."""
    link = generation / generations.TOPICS_DIR
    if link.is_symlink() and os.readlink(link) == target.name:
        return
    shutil.rmtree(target, ignore_errors=True)


def replace_topics_dir(root: Path, batches: Iterable[Sequence[Mapping[str, Any]]]) -> Path | None:
    """Replace the sentence topics of the current generation with the rows of ``batches``.

    Every non-empty batch is written to one file of a new hidden ``<gen>/.topics-<uuid>/`` directory, then the
    ``<gen>/topics`` symlink is swapped to it with one ``os.replace`` and older topics directories are deleted (see
    ``swap_topics_dir``, which keeps the directory linked before). With no rows, an empty directory is still swapped
    in, so the generation has no topics.

    Args:
        root: The analytics data directory.
        batches: Rows keyed by ``SENTENCE_TOPIC_SCHEMA.names``, in batches. Consumed lazily, one batch per file.

    Returns:
        The new hidden directory, or ``None`` when ``CURRENT`` is missing, invalid or names a missing generation
        (nothing is written).

    Raises:
        Exception: Whatever reading ``batches``, writing or swapping the link raised. The new directory is deleted and
            the current ``topics`` link is left as it was.
    """
    generation = generations.current_generation_dir(root)
    if generation is None:
        return None
    target = new_topics_dir(generation)
    try:
        for rows in batches:
            write_topic_rows(target, rows)
        swap_topics_dir(generation, target)
    except BaseException:
        discard_topics_dir(generation, target)
        raise
    return target


def _kb_root(generation: Path) -> Path:
    kb_dir = generation / generations.KB_DIR
    kb_dir.mkdir(parents=True, exist_ok=True)
    return kb_dir


def new_kb_entities_dir(generation: Path, *, hidden: bool = True) -> Path:
    """Create and return a new, empty ``<generation>/kb/.kb-entities-<uuid>/`` (or visible for rebuild)."""
    kb_dir = _kb_root(generation)
    directory = kb_dir / f"{'.' if hidden else ''}kb-{generations.KB_ENTITIES_DIR}-{uuid.uuid4().hex}"
    directory.mkdir()
    return directory


def write_kb_entity_rows(directory: Path, rows: Sequence[Mapping[str, Any]]) -> Path | None:
    """Write ``rows`` (keyed by ``KB_ENTITY_SCHEMA.names``) to one new file in ``directory``."""
    if not rows:
        return None
    return write_annotation_file(directory, pa.Table.from_pylist(list(rows), schema=KB_ENTITY_SCHEMA))


def link_kb_entities_dir(generation: Path, target: Path) -> str | None:
    """Atomically point ``<generation>/kb/entities`` at ``target`` via ``os.replace``."""
    kb_dir = _kb_root(generation)
    if target.parent != kb_dir or not _KB_ENTITIES_TARGET_PATTERN.fullmatch(target.name):
        raise ValueError(f"{target} is not a kb entities directory of generation {generation.name}")
    link = kb_dir / generations.KB_ENTITIES_DIR
    previous = os.readlink(link) if link.is_symlink() else None
    tmp_link = kb_dir / f".kb-{generations.KB_ENTITIES_DIR}-link-{uuid.uuid4().hex}.tmp"
    try:
        tmp_link.symlink_to(target.name, target_is_directory=True)
        os.replace(tmp_link, link)
    except BaseException:
        tmp_link.unlink(missing_ok=True)
        raise
    return previous


def swap_kb_entities_dir(generation: Path, target: Path) -> None:
    """Link ``<generation>/kb/entities`` to ``target`` and prune older entity directories (keeping previous)."""
    kb_dir = _kb_root(generation)
    previous = link_kb_entities_dir(generation, target)
    keep = {target.name, previous}
    try:
        old = [p for p in kb_dir.iterdir() if p.name not in keep and _KB_ENTITIES_TARGET_PATTERN.fullmatch(p.name)]
    except OSError:
        logger.exception("Failed to list old KB entity snapshot directories of %s", generation.name)
        return
    for path in old:
        try:
            shutil.rmtree(path)
        except OSError:
            logger.exception("Failed to delete old KB entity snapshot directory %s", path.name)


def discard_kb_entities_dir(generation: Path, target: Path) -> None:
    """Delete ``target`` unless ``<generation>/kb/entities`` links to it."""
    link = generation / generations.KB_DIR / generations.KB_ENTITIES_DIR
    if link.is_symlink() and os.readlink(link) == target.name:
        return
    shutil.rmtree(target, ignore_errors=True)


def replace_kb_entities_dir(root: Path, batches: Iterable[Sequence[Mapping[str, Any]]]) -> Path | None:
    """Atomically replace ``<gen>/kb/entities`` in the current generation with rows from ``batches``."""
    generation = generations.current_generation_dir(root)
    if generation is None:
        return None
    target = new_kb_entities_dir(generation)
    try:
        for rows in batches:
            write_kb_entity_rows(target, rows)
        swap_kb_entities_dir(generation, target)
    except BaseException:
        discard_kb_entities_dir(generation, target)
        raise
    return target


def new_kb_mentions_dir(generation: Path, *, hidden: bool = True) -> Path:
    """Create and return a new, empty ``<generation>/kb/.kb-mentions-<uuid>/`` (or visible for rebuild)."""
    kb_dir = _kb_root(generation)
    directory = kb_dir / f"{'.' if hidden else ''}kb-{generations.KB_MENTIONS_DIR}-{uuid.uuid4().hex}"
    directory.mkdir()
    return directory


def write_kb_mention_rows(directory: Path, rows: Sequence[Mapping[str, Any]]) -> Path | None:
    """Write ``rows`` (keyed by ``KB_MENTION_SCHEMA.names``) to one new file in ``directory``."""
    if not rows:
        return None
    return write_annotation_file(directory, pa.Table.from_pylist(list(rows), schema=KB_MENTION_SCHEMA))


def link_kb_mentions_dir(generation: Path, target: Path) -> str | None:
    """Atomically point ``<generation>/kb/mentions`` at ``target`` via ``os.replace``."""
    kb_dir = _kb_root(generation)
    if target.parent != kb_dir or not _KB_MENTIONS_TARGET_PATTERN.fullmatch(target.name):
        raise ValueError(f"{target} is not a kb mentions directory of generation {generation.name}")
    link = kb_dir / generations.KB_MENTIONS_DIR
    previous = os.readlink(link) if link.is_symlink() else None
    legacy_name: str | None = None
    if link.exists() and not link.is_symlink() and link.is_dir():
        legacy_name = f".kb-{generations.KB_MENTIONS_DIR}-{uuid.uuid4().hex}"
        os.rename(link, kb_dir / legacy_name)
        previous = legacy_name
    tmp_link = kb_dir / f".kb-{generations.KB_MENTIONS_DIR}-link-{uuid.uuid4().hex}.tmp"
    try:
        tmp_link.symlink_to(target.name, target_is_directory=True)
        os.replace(tmp_link, link)
    except BaseException:
        tmp_link.unlink(missing_ok=True)
        if legacy_name is not None and not link.exists() and not link.is_symlink():
            os.rename(kb_dir / legacy_name, link)
        raise
    return previous


def swap_kb_mentions_dir(generation: Path, target: Path) -> None:
    """Link ``<generation>/kb/mentions`` to ``target`` and prune older mentions directories (keeping previous)."""
    kb_dir = _kb_root(generation)
    previous = link_kb_mentions_dir(generation, target)
    keep = {target.name, previous}
    try:
        old = [p for p in kb_dir.iterdir() if p.name not in keep and _KB_MENTIONS_TARGET_PATTERN.fullmatch(p.name)]
    except OSError:
        logger.exception("Failed to list old KB mention snapshot directories of %s", generation.name)
        return
    for path in old:
        try:
            shutil.rmtree(path)
        except OSError:
            logger.exception("Failed to delete old KB mention snapshot directory %s", path.name)


def discard_kb_mentions_dir(generation: Path, target: Path) -> None:
    """Delete ``target`` unless ``<generation>/kb/mentions`` links to it."""
    link = generation / generations.KB_DIR / generations.KB_MENTIONS_DIR
    if link.is_symlink() and os.readlink(link) == target.name:
        return
    shutil.rmtree(target, ignore_errors=True)


def write_kb_job_mentions(root: Path, job_id: int, rows: Sequence[Mapping[str, Any]]) -> Path | None:
    """Append a job's KB mention rows to ``<gen>/kb/mentions/job-<job_id>/<uuid>.parquet``.

    Existing jobs' directories under ``kb/mentions/`` are never modified.
    """
    if not rows:
        return None
    generation = generations.current_generation_dir(root)
    if generation is None:
        return None
    kb_dir = _kb_root(generation)
    mentions_link = kb_dir / generations.KB_MENTIONS_DIR
    if not mentions_link.exists() and not mentions_link.is_symlink():
        initial = new_kb_mentions_dir(generation)
        link_kb_mentions_dir(generation, initial)
    job_dir = mentions_link / f"job-{job_id}"
    return write_kb_mention_rows(job_dir, rows)
