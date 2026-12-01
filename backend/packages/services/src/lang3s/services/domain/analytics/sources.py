"""Ibis tables over the published analytics Parquet files. Callers pass in the connection; nothing is opened here."""

from pathlib import Path

import ibis
import ibis.expr.types as ir
from ibis.backends.duckdb import Backend as DuckDBBackend

from .schemas import AnnotationFilter


def annotations(con: DuckDBBackend, root: Path, filters: AnnotationFilter | None = None) -> ir.Table | None:
    """Return all published annotations under ``<root>/annotations/*/`` as one corpus table.

    Every job directory is read (``job-N/`` and the older ``job_id=N/``) without Hive partitioning, so the table has
    no ``job_id`` column.

    Each non-``None`` field of ``filters`` keeps only the rows whose column of the same name equals it.

    Returns:
        The table, or ``None`` when no published Parquet files exist.

    Raises:
        ValueError: If a field of ``filters`` names no column of the table, even when its value is ``None``.
    """
    annotations_dir = root / "annotations"
    if not any(annotations_dir.glob("*/*.parquet")):
        return None
    t = con.read_parquet(str(annotations_dir / "*" / "*.parquet"), hive_partitioning=False)
    if filters is None:
        return t
    for name in type(filters).model_fields:
        if name not in t.columns:
            raise ValueError(f"annotation filter field {name!r} has no matching column")
        value = getattr(filters, name)
        if value is not None:
            t = t.filter(t[name] == ibis.literal(value))
    return t
