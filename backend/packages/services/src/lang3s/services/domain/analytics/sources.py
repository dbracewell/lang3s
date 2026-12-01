"""Ibis tables over the published analytics Parquet files. Callers pass in the connection; nothing is opened here."""

from pathlib import Path

import ibis
import ibis.expr.types as ir
from ibis.backends.duckdb import Backend as DuckDBBackend

from .schemas import AnnotationFilter

_ANNOTATIONS_GLOB = "annotations/job_id=*/*.parquet"


def annotations(con: DuckDBBackend, root: Path, filters: AnnotationFilter | None = None) -> ir.Table | None:
    """Return the published annotations under ``<root>/annotations/job_id=N/`` (with a ``job_id`` column).

    Each non-``None`` field of ``filters`` keeps only the rows whose column of the same name equals it.

    Returns:
        The table, or ``None`` when no published Parquet files exist.

    Raises:
        ValueError: If a field of ``filters`` names no column of the table, even when its value is ``None``.
    """
    if not any(root.glob(_ANNOTATIONS_GLOB)):
        return None
    t = con.read_parquet(str(root / _ANNOTATIONS_GLOB), hive_partitioning=True)
    if filters is None:
        return t
    for name in type(filters).model_fields:
        if name not in t.columns:
            raise ValueError(f"annotation filter field {name!r} has no matching column")
        value = getattr(filters, name)
        if value is not None:
            t = t.filter(t[name] == ibis.literal(value))
    return t
