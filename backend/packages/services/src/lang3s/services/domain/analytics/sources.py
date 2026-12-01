"""Ibis tables over the published analytics Parquet files. Callers pass in the connection; nothing is opened here."""

from pathlib import Path

import ibis.expr.types as ir
from ibis.backends.duckdb import Backend as DuckDBBackend

_ANNOTATIONS_GLOB = "annotations/job_id=*/*.parquet"


def annotations(con: DuckDBBackend, root: Path) -> ir.Table | None:
    """Return the published annotations under ``<root>/annotations/job_id=N/`` (with a ``job_id`` column).

    Returns:
        The table, or ``None`` when no published Parquet files exist.
    """
    if not any(root.glob(_ANNOTATIONS_GLOB)):
        return None
    return con.read_parquet(str(root / _ANNOTATIONS_GLOB), hive_partitioning=True)
