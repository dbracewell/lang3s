"""Ibis tables over the published analytics Parquet files. Callers pass in the connection; nothing is opened here."""

from pathlib import Path

import ibis
import ibis.expr.types as ir
from ibis.backends.duckdb import Backend as DuckDBBackend

from . import generations

SOURCE_COLUMN = "source"
"""Snapshot column added by story 060. Files written before it have no such column and read as ``null`` for it."""


def annotations(con: DuckDBBackend, root: Path, *, generation: Path | None = None) -> ir.Table | None:
    """Return all published annotations of the current snapshot generation as one corpus table.

    ``<root>/CURRENT`` is read once to find the generation (unless ``generation`` is supplied directly), and only
    ``<root>/<gen>/annotations/*/*.parquet`` is read. A root without ``CURRENT`` reads the older
    ``<root>/annotations/*/*.parquet`` layout. Every job directory is read (``job-N/`` and the older ``job_id=N/``)
    without Hive partitioning, so the table has no ``job_id`` column. Files are combined by column name, so files
    written before the ``source`` column existed read as ``null`` for it.

    Returns:
        The table, or ``None`` when no published Parquet files exist, or when ``CURRENT`` is invalid or names a missing
        generation directory (logged as an error).
    """
    annotations_dir = (
        generation / "annotations" if generation is not None else generations.current_annotations_dir(root)
    )
    if annotations_dir is None or not any(annotations_dir.glob("*/*.parquet")):
        return None
    t = con.read_parquet(str(annotations_dir / "*" / "*.parquet"), hive_partitioning=False, union_by_name=True)
    if SOURCE_COLUMN not in t.columns:
        t = t.mutate(**{SOURCE_COLUMN: ibis.null().cast("string")})
    return t


def _job_subdir_table(
    con: DuckDBBackend, root: Path, subdir: str, *, generation: Path | None = None
) -> ir.Table | None:
    annotations_dir = (
        generation / "annotations" if generation is not None else generations.current_annotations_dir(root)
    )
    if annotations_dir is None or not any(annotations_dir.glob(f"*/{subdir}/*.parquet")):
        return None
    return con.read_parquet(
        str(annotations_dir / "*" / subdir / "*.parquet"), hive_partitioning=False, union_by_name=True
    )


def documents(con: DuckDBBackend, root: Path, *, generation: Path | None = None) -> ir.Table | None:
    """Return the document rows (``DOCUMENT_SCHEMA``) of the current snapshot generation as one table.

    Reads ``<annotations dir>/*/documents/*.parquet`` of the directory ``annotations`` reads.
    ``<root>/CURRENT`` finds the generation, unless ``generation`` is supplied, which is then read directly.

    Returns:
        The table, or ``None`` when there are no document files (as in generations published before story 076), or
        when ``CURRENT`` is invalid or names a missing generation directory.
    """
    return _job_subdir_table(con, root, generations.DOCUMENTS_DIR, generation=generation)


def sentences(con: DuckDBBackend, root: Path, *, generation: Path | None = None) -> ir.Table | None:
    """Return the sentence rows (``SENTENCE_SCHEMA``) of the current snapshot generation as one table.

    Reads ``<annotations dir>/*/sentences/*.parquet`` of the directory ``annotations`` reads.
    ``<root>/CURRENT`` finds the generation, unless ``generation`` is supplied, which is then read directly.

    Returns:
        The table, or ``None`` when there are no sentence files (as in generations published before story 076), or
        when ``CURRENT`` is invalid or names a missing generation directory.
    """
    return _job_subdir_table(con, root, generations.SENTENCES_DIR, generation=generation)


def sentence_topics(con: DuckDBBackend, root: Path, *, generation: Path | None = None) -> ir.Table | None:
    """Return the sentence topic rows (``SENTENCE_TOPIC_SCHEMA``) of the current snapshot generation as one table.

    Reads ``<root>/<gen>/topics/*.parquet``, following the ``topics`` symlink (see ``snapshots.replace_topics_dir``).
    The symlink is resolved once, so a concurrent swap can't change the directory between the check and the read.
    ``<root>/CURRENT`` finds the generation, unless ``generation`` is supplied, which is then read directly.

    Returns:
        The table, or ``None`` when there are no topic files, when there is no ``CURRENT``, or when ``CURRENT`` is
        invalid or names a missing generation directory.
    """
    resolved_gen = generation if generation is not None else generations.current_generation_dir(root)
    if resolved_gen is None:
        return None
    topics_dir = (resolved_gen / generations.TOPICS_DIR).resolve()
    if not any(topics_dir.glob("*.parquet")):
        return None
    return con.read_parquet(str(topics_dir / "*.parquet"), hive_partitioning=False, union_by_name=True)


def kb_entities(con: DuckDBBackend, root: Path, *, generation: Path | None = None) -> ir.Table | None:
    """Return the KB entity rows (``KB_ENTITY_SCHEMA``) of the current snapshot generation, or ``None`` if absent."""
    resolved_gen = generation if generation is not None else generations.current_generation_dir(root)
    if resolved_gen is None:
        return None
    entities_dir = resolved_gen / generations.KB_DIR / generations.KB_ENTITIES_DIR
    if not entities_dir.exists():
        return None
    resolved_dir = entities_dir.resolve()
    if not any(resolved_dir.glob("*.parquet")):
        return None
    return con.read_parquet(str(resolved_dir / "*.parquet"), hive_partitioning=False, union_by_name=True)


def kb_mentions(con: DuckDBBackend, root: Path, *, generation: Path | None = None) -> ir.Table | None:
    """Return the KB mention rows (``KB_MENTION_SCHEMA``) of the current snapshot generation, or ``None`` if absent."""
    resolved_gen = generation if generation is not None else generations.current_generation_dir(root)
    if resolved_gen is None:
        return None
    mentions_dir = resolved_gen / generations.KB_DIR / generations.KB_MENTIONS_DIR
    if not mentions_dir.exists():
        return None
    resolved_dir = mentions_dir.resolve()
    if not any(resolved_dir.glob("*/*.parquet")):
        return None
    return con.read_parquet(str(resolved_dir / "*" / "*.parquet"), hive_partitioning=False, union_by_name=True)
