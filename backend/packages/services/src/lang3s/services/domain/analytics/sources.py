"""Ibis tables over the published analytics Parquet files. Callers pass in the connection; nothing is opened here."""

from pathlib import Path

import ibis
import ibis.expr.types as ir
from ibis.backends.duckdb import Backend as DuckDBBackend

from . import generations
from .schemas import AnnotationFilter

SOURCE_COLUMN = "source"
"""Snapshot column added by story 060. Files written before it have no such column and read as ``null`` for it."""


def annotations(con: DuckDBBackend, root: Path, filters: AnnotationFilter | None = None) -> ir.Table | None:
    """Return all published annotations of the current snapshot generation as one corpus table.

    ``<root>/CURRENT`` is read once to find the generation, and only ``<root>/<gen>/annotations/*/*.parquet`` is read.
    A root without ``CURRENT`` reads the older ``<root>/annotations/*/*.parquet`` layout. Every job directory is read
    (``job-N/`` and the older ``job_id=N/``) without Hive partitioning, so the table has no ``job_id`` column. Files
    are combined by column name, so files written before the ``source`` column existed read as ``null`` for it.

    Each non-``None`` field of ``filters`` keeps only the rows whose column of the same name equals it.

    Returns:
        The table, or ``None`` when no published Parquet files exist, or when ``CURRENT`` is invalid or names a missing
        generation directory (logged as an error).

    Raises:
        ValueError: If a field of ``filters`` names no column of the table, even when its value is ``None``.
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
        if name not in t.columns:
            raise ValueError(f"annotation filter field {name!r} has no matching column")
        value = getattr(filters, name)
        if value is not None:
            t = t.filter(t[name] == ibis.literal(value))
    return t
