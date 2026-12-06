"""Ibis tables over the published analytics Parquet files. Callers pass in the connection; nothing is opened here."""

from collections.abc import Sequence
from pathlib import Path

import ibis
import ibis.expr.types as ir
from ibis.backends.duckdb import Backend as DuckDBBackend

from . import generations
from .schemas import AnnotationFilter

SOURCE_COLUMN = "source"
"""Snapshot column added by story 060. Files written before it have no such column and read as ``null`` for it."""

NODE_FILTER = "node"
"""The one ``AnnotationFilter`` field with no column: it is applied through the ``node_mappings`` of its subtree."""


def annotations(
    con: DuckDBBackend,
    root: Path,
    filters: AnnotationFilter | None = None,
    node_mappings: Sequence[str] | None = None,
) -> ir.Table | None:
    """Return all published annotations of the current snapshot generation as one corpus table.

    ``<root>/CURRENT`` is read once to find the generation, and only ``<root>/<gen>/annotations/*/*.parquet`` is read.
    A root without ``CURRENT`` reads the older ``<root>/annotations/*/*.parquet`` layout. Every job directory is read
    (``job-N/`` and the older ``job_id=N/``) without Hive partitioning, so the table has no ``job_id`` column. Files
    are combined by column name, so files written before the ``source`` column existed read as ``null`` for it.

    Each non-``None`` field of ``filters`` keeps only the rows whose column of the same name equals it, except ``node``:
    when ``filters.node`` is set, only rows whose ``mapping`` is one of ``node_mappings`` (the mappings of that ontology
    node and its descendants) are kept. An empty ``node_mappings`` keeps no rows, and a null mapping never matches.
    ``node_mappings`` is ignored when ``filters.node`` is unset.

    Returns:
        The table, or ``None`` when no published Parquet files exist, or when ``CURRENT`` is invalid or names a missing
        generation directory (logged as an error).

    Raises:
        ValueError: If a field of ``filters`` other than ``node`` names no column of the table, even when its value is
            ``None``, or if ``filters.node`` is set and ``node_mappings`` is ``None``.
    """
    annotations_dir = generations.current_annotations_dir(root)
    if annotations_dir is None or not any(annotations_dir.glob("*/*.parquet")):
        return None
    t = con.read_parquet(str(annotations_dir / "*" / "*.parquet"), hive_partitioning=False, union_by_name=True)
    if SOURCE_COLUMN not in t.columns:
        t = t.mutate(**{SOURCE_COLUMN: ibis.null().cast("string")})
    if filters is None:
        return t
    for name in type(filters).model_fields:
        if name == NODE_FILTER:
            continue
        if name not in t.columns:
            raise ValueError(f"annotation filter field {name!r} has no matching column")
        value = getattr(filters, name)
        if value is not None:
            t = t.filter(t[name] == ibis.literal(value))
    if filters.node is not None:
        if node_mappings is None:
            raise ValueError("annotation filter field 'node' needs the mappings of its ontology subtree")
        t = t.filter(t.mapping.isin(list(node_mappings)) if node_mappings else ibis.literal(False))
    return t


def _job_subdir_table(con: DuckDBBackend, root: Path, subdir: str) -> ir.Table | None:
    annotations_dir = generations.current_annotations_dir(root)
    if annotations_dir is None or not any(annotations_dir.glob(f"*/{subdir}/*.parquet")):
        return None
    return con.read_parquet(
        str(annotations_dir / "*" / subdir / "*.parquet"), hive_partitioning=False, union_by_name=True
    )


def documents(con: DuckDBBackend, root: Path) -> ir.Table | None:
    """Return the document rows (``DOCUMENT_SCHEMA``) of the current snapshot generation as one table.

    Reads ``<annotations dir>/*/documents/*.parquet`` of the directory ``annotations`` reads.

    Returns:
        The table, or ``None`` when there are no document files (as in generations published before story 076), or
        when ``CURRENT`` is invalid or names a missing generation directory.
    """
    return _job_subdir_table(con, root, generations.DOCUMENTS_DIR)


def sentences(con: DuckDBBackend, root: Path) -> ir.Table | None:
    """Return the sentence rows (``SENTENCE_SCHEMA``) of the current snapshot generation as one table.

    Reads ``<annotations dir>/*/sentences/*.parquet`` of the directory ``annotations`` reads.

    Returns:
        The table, or ``None`` when there are no sentence files (as in generations published before story 076), or
        when ``CURRENT`` is invalid or names a missing generation directory.
    """
    return _job_subdir_table(con, root, generations.SENTENCES_DIR)


def sentence_topics(con: DuckDBBackend, root: Path) -> ir.Table | None:
    """Return the sentence topic rows (``SENTENCE_TOPIC_SCHEMA``) of the current snapshot generation as one table.

    Reads ``<root>/<gen>/topics/*.parquet``, following the ``topics`` symlink (see ``snapshots.replace_topics_dir``).

    Returns:
        The table, or ``None`` when there are no topic files, when there is no ``CURRENT``, or when ``CURRENT`` is
        invalid or names a missing generation directory.
    """
    generation = generations.current_generation_dir(root)
    if generation is None:
        return None
    topics_dir = generation / generations.TOPICS_DIR
    if not any(topics_dir.glob("*.parquet")):
        return None
    return con.read_parquet(str(topics_dir / "*.parquet"), hive_partitioning=False, union_by_name=True)
