"""Build the backend's Postgres schema from the current models: ``python -m lang3s.services.db push``.

Meant for new or development databases. It creates what is missing and never migrates or drops anything, then
stamps the database at the Alembic head so ``alembic upgrade head`` has nothing to apply.
``push`` also loads the default ontology; ``seed-ontology`` loads only the ontology.
``prepare`` creates an empty database or migrates an existing one, so it can run on every start (see ``prepare.py``).
``nuke --yes`` drops and recreates the ``public`` schema, deleting every table and row in it, then deletes the
analytics data directory.
"""

import argparse
import importlib
import importlib.util
import pkgutil
import shutil
from collections.abc import Sequence
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, create_engine, make_url, text
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

from lang3s.core import config, get_logger

from ..common.base_model import Base
from ..common.db import sync_database_url
from ..domain.ontology.seed import OntologySeedError, seed_ontology

EXTENSIONS = ("vector", "pgroonga", "ltree")
MAX_PARTITIONS = 64
TEXT_ANNOTATION_PARTITIONS = 10
NUKE_STATEMENTS = (
    "DROP SCHEMA public CASCADE",
    "CREATE SCHEMA public",
    "GRANT ALL ON SCHEMA public TO CURRENT_USER",
    "GRANT ALL ON SCHEMA public TO PUBLIC",
)
PREPARE_CONNECT_TIMEOUT = 5
ALEMBIC_INI = Path(__file__).resolve().parents[4] / "alembic.ini"

logger = get_logger(__name__)


class ExtensionError(Exception):
    """A required Postgres extension could not be created. Carries only the extension name."""

    def __init__(self, extension: str) -> None:
        super().__init__(f"could not create extension {extension}")
        self.extension = extension


class SchemaStepError(Exception):
    """A schema step (``tables`` or ``partitions``) failed. Carries only the step and the error's class name."""

    def __init__(self, step: str, error_class: str) -> None:
        super().__init__(f"{error_class} while creating {step}")
        self.step = step
        self.error_class = error_class


def import_models() -> None:
    """Import common.base (text models and DDL listeners) and every ``domain.<name>.models`` module."""
    importlib.import_module("lang3s.services.common.base")
    domain = importlib.import_module("lang3s.services.domain")
    for info in pkgutil.iter_modules(domain.__path__, f"{domain.__name__}."):
        if info.ispkg and importlib.util.find_spec(f"{info.name}.models") is not None:
            importlib.import_module(f"{info.name}.models")


def create_hash_partitions(conn: Connection, table: str, modulus: int) -> None:
    """Create ``<table>_part_<r>`` hash partitions of a partitioned table in ``Base.metadata``, if they don't exist."""
    import_models()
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


def create_schema(conn: Connection) -> None:
    """Create the extensions, every missing model table and the text annotation partitions.

    Runs inside the caller's transaction and never commits or rolls back itself.
    """
    quote = conn.dialect.identifier_preparer.quote
    for extension in EXTENSIONS:
        try:
            conn.execute(text(f"CREATE EXTENSION IF NOT EXISTS {quote(extension)}"))
        except SQLAlchemyError:
            raise ExtensionError(extension) from None
    import_models()
    try:
        Base.metadata.create_all(conn, checkfirst=True)
    except SQLAlchemyError as error:
        raise SchemaStepError("tables", type(error).__name__) from None
    try:
        create_hash_partitions(conn, "text_annotations", TEXT_ANNOTATION_PARTITIONS)
    except SQLAlchemyError as error:
        raise SchemaStepError("partitions", type(error).__name__) from None


def push(conn: Connection) -> None:
    """Create the schema (``create_schema``), then seed the ontology.

    Runs inside the caller's transaction and never commits or rolls back itself.
    """
    create_schema(conn)
    seed_ontology(conn)


def stamp_head(conn: Connection) -> None:
    """Record the Alembic head revision on ``conn`` without running any migration, committing or rolling back."""
    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
    MigrationContext.configure(conn).stamp(script, "head")


def nuke(conn: Connection) -> None:
    """Drop the ``public`` schema with everything in it, then recreate it with the default grants.

    Runs inside the caller's transaction and never commits or rolls back itself.
    """
    for statement in NUKE_STATEMENTS:
        conn.execute(text(statement))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lang3s.services.db")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("push", help="create the extensions, tables and partitions, then load the ontology")
    commands.add_parser("prepare", help="create an empty database, or apply the missing migrations to an existing one")
    commands.add_parser("seed-ontology", help="load the missing default ontology nodes and mappings")
    nuke_parser = commands.add_parser(
        "nuke", help="drop and recreate the public schema and delete the analytics data directory"
    )
    nuke_parser.add_argument("--yes", action="store_true", help="confirm that every table and row may be deleted")
    args = parser.parse_args(argv)
    if args.command == "push":
        return _run_push()
    if args.command == "prepare":
        return _run_prepare()
    if args.command == "seed-ontology":
        return _run_seed()
    if args.command == "nuke":
        if not args.yes:
            logger.error(
                "nuke deletes every table and row in the public schema and the analytics data directory. "
                "Pass --yes to confirm."
            )
            return 1
        return _run_nuke()
    parser.error(f"unknown command {args.command!r}")  # pragma: no cover - argparse rejects unknown subcommands first


def _log_seed_error(error: OntologySeedError) -> None:
    logger.error("Could not load the ontology: %s. Nothing was loaded.", error)


def _create_engine(connect_timeout: int | None = None) -> Engine | None:
    """Build the sync engine, or log that the database URL is invalid and return ``None``.

    ``connect_timeout`` limits each connection attempt, in seconds, unless the URL sets its own.

    The URL and the parser's message are never logged, since either may contain credentials. SQLAlchemy raises
    ``ArgumentError`` for an unparseable URL and ``ValueError`` for some malformed parts, such as a non-numeric port.
    """
    url = sync_database_url(config.require_database_url())
    try:
        if connect_timeout is not None and "connect_timeout" not in make_url(url).query:
            return create_engine(url, connect_args={"connect_timeout": connect_timeout})
        return create_engine(url)
    except (ArgumentError, ValueError):
        logger.error("The database URL is invalid. Check DATABASE_URL. Nothing was changed.")
        return None


_STEP_ACTIONS = {
    "connect": "connect to the database",
    "wipe": "wipe the public schema",
    "ontology": "load the ontology",
    "stamp": "stamp the database at the Alembic head",
    "commit": "commit the changes",
}


def _log_step_error(step: str, error: Exception) -> None:
    """Log that ``step`` failed, naming only the step and the error's class.

    The error itself is never logged, since its message may hold the database URL.
    """
    logger.error("Could not %s: %s. Nothing was changed.", _STEP_ACTIONS[step], type(error).__name__)


def log_push_error(step: str, error: Exception) -> None:
    """Log why creating the database failed at ``step`` (a ``_STEP_ACTIONS`` key), without revealing the URL."""
    if isinstance(error, ExtensionError):
        logger.error(
            "Could not create the %s extension. It must be installed on the server and usually needs a superuser. "
            "Nothing was created.",
            error.extension,
        )
    elif isinstance(error, SchemaStepError):
        logger.error("Could not create the %s: %s. Nothing was created.", error.step, error.error_class)
    elif isinstance(error, OntologySeedError):
        _log_seed_error(error)
    else:
        _log_step_error(step, error)


def _run_push() -> int:
    engine = _create_engine()
    if engine is None:
        return 1
    step = "connect"
    try:
        with engine.begin() as conn:
            step = "ontology"
            push(conn)
            step = "stamp"
            stamp_head(conn)
            step = "commit"
    except (ExtensionError, SchemaStepError, OntologySeedError, SQLAlchemyError) as error:
        log_push_error(step, error)
        return 1
    finally:
        engine.dispose()
    logger.info("Database schema is up to date")
    return 0


def _run_prepare() -> int:
    from .prepare import run_prepare  # prepare.py imports this package

    engine = _create_engine(connect_timeout=PREPARE_CONNECT_TIMEOUT)
    if engine is None:
        return 1
    try:
        return run_prepare(engine)
    finally:
        engine.dispose()


def _run_seed() -> int:
    engine = _create_engine()
    if engine is None:
        return 1
    step = "connect"
    try:
        with engine.begin() as conn:
            step = "ontology"
            result = seed_ontology(conn)
            step = "commit"
    except OntologySeedError as error:
        _log_seed_error(error)
        return 1
    except SQLAlchemyError as error:
        _log_step_error(step, error)
        return 1
    finally:
        engine.dispose()
    logger.info("Ontology loaded: %d nodes and %d mappings added", result.nodes_inserted, result.mappings_inserted)
    return 0


def _run_nuke() -> int:
    engine = _create_engine()
    if engine is None:
        return 1
    step = "connect"
    try:
        with engine.begin() as conn:
            step = "wipe"
            nuke(conn)
            step = "commit"
    except SQLAlchemyError as error:
        _log_step_error(step, error)
        return 1
    finally:
        engine.dispose()
    logger.info("Database public schema wiped")
    return _delete_analytics_data()


def _delete_analytics_data() -> int:
    """Delete ``config.analytics_data_dir`` with everything in it, after the database was wiped.

    A missing directory is not an error. Any other ``OSError``, including a ``FileNotFoundError`` for a file that
    vanished mid-walk while the directory still exists, is logged by class name only, never the path or message.
    """
    try:
        shutil.rmtree(config.analytics_data_dir)
    except OSError as error:
        if isinstance(error, FileNotFoundError) and not config.analytics_data_dir.exists():
            logger.info("No analytics data directory to delete")
            return 0
        logger.error("Could not delete the analytics data: %s. The database was already wiped.", type(error).__name__)
        return 1
    logger.info("Analytics data deleted")
    return 0
