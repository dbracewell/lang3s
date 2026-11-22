"""Build the backend's Postgres schema from the current models: ``python -m lang3s.services.db push``.

Meant for new or development databases. It creates what is missing and never migrates or drops anything.
"""

import argparse
import importlib
import importlib.util
import pkgutil
from collections.abc import Sequence

from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from lang3s.core import config, get_logger

from ..common.base_model import Base
from ..common.db import sync_database_url

EXTENSIONS = ("vector", "pgroonga", "ltree")
MAX_PARTITIONS = 64
TEXT_ANNOTATION_PARTITIONS = 10

logger = get_logger(__name__)


class ExtensionError(Exception):
    """A required Postgres extension could not be created. Carries only the extension name."""

    def __init__(self, extension: str) -> None:
        super().__init__(f"could not create extension {extension}")
        self.extension = extension


def _import_models() -> None:
    """Import common.base (text models and DDL listeners) and every ``domain.<name>.models`` module."""
    importlib.import_module("lang3s.services.common.base")
    domain = importlib.import_module("lang3s.services.domain")
    for info in pkgutil.iter_modules(domain.__path__, f"{domain.__name__}."):
        if info.ispkg and importlib.util.find_spec(f"{info.name}.models") is not None:
            importlib.import_module(f"{info.name}.models")


def create_hash_partitions(conn: Connection, table: str, modulus: int) -> None:
    """Create ``<table>_part_<r>`` hash partitions of a partitioned table in ``Base.metadata``, if they don't exist."""
    _import_models()
    model_table = Base.metadata.tables.get(table) if isinstance(table, str) else None
    if model_table is None:
        raise ValueError(f"{table!r} is not a table in Base.metadata")
    partition_by = model_table.dialect_options["postgresql"].get("partition_by")
    if not isinstance(partition_by, str) or not partition_by.lstrip().upper().startswith("HASH"):
        raise ValueError(f"{table!r} is not hash-partitioned")
    if isinstance(modulus, bool) or not isinstance(modulus, int) or not 1 <= modulus <= MAX_PARTITIONS:
        raise ValueError(f"modulus must be an int from 1 to {MAX_PARTITIONS}")

    quote = conn.dialect.identifier_preparer.quote
    parent = quote(table)
    for remainder in range(modulus):
        partition = quote(f"{table}_part_{remainder}")
        conn.execute(
            text(
                f"CREATE TABLE IF NOT EXISTS {partition} PARTITION OF {parent} "
                f"FOR VALUES WITH (MODULUS {modulus:d}, REMAINDER {remainder:d})"
            )
        )


def push(conn: Connection) -> None:
    """Create the extensions, every missing model table and the text annotation partitions.

    Runs inside the caller's transaction and never commits or rolls back itself.
    """
    quote = conn.dialect.identifier_preparer.quote
    for extension in EXTENSIONS:
        try:
            conn.execute(text(f"CREATE EXTENSION IF NOT EXISTS {quote(extension)}"))
        except SQLAlchemyError:
            raise ExtensionError(extension) from None
    _import_models()
    Base.metadata.create_all(conn, checkfirst=True)
    create_hash_partitions(conn, "text_annotations", TEXT_ANNOTATION_PARTITIONS)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lang3s.services.db")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("push", help="create the extensions, tables and partitions for the current models")
    args = parser.parse_args(argv)
    if args.command != "push":  # pragma: no cover - argparse rejects unknown subcommands first
        parser.error(f"unknown command {args.command!r}")
    return _run_push()


def _run_push() -> int:
    engine = create_engine(sync_database_url(config.require_database_url()))
    try:
        with engine.begin() as conn:
            push(conn)
    except ExtensionError as error:
        logger.error(
            "Could not create the %s extension. It must be installed on the server and usually needs a superuser. "
            "Nothing was created.",
            error.extension,
        )
        return 1
    finally:
        engine.dispose()
    logger.info("Database schema is up to date")
    return 0
