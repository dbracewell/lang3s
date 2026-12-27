"""Bring any Lang3s database up to date: ``python -m lang3s.services.db prepare``.

An empty database is built from the models and stamped at the Alembic head. A stamped one gets the migrations it is
missing. A database in any other state is refused. An advisory lock makes concurrent runs wait for each other.
Errors are logged by class name only, since their messages may hold the database URL.
"""

import time

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, func, inspect, select
from sqlalchemy.exc import OperationalError

from lang3s.core import get_logger

from ..common.base_model import Base
from . import ALEMBIC_INI, import_models, log_push_error, push, stamp_head

# Any constant works, as long as every version of Lang3s uses the same one.
LOCK_KEY = 0x4C616E67
RETRY_SECONDS = 60
RETRY_PAUSE_SECONDS = 2

logger = get_logger(__name__)


def run_prepare(engine: Engine) -> int:
    """Create or migrate the database and return the exit code. The caller disposes of ``engine``."""
    import_models()
    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
    conn = _connect(engine)
    if conn is None:
        return 1
    try:
        return _prepare_locked(engine, conn, script)
    finally:
        _release(conn)


def _connect(engine: Engine) -> Connection | None:
    """Connect, retrying for up to ``RETRY_SECONDS`` while the database is unreachable."""
    deadline = time.monotonic() + RETRY_SECONDS
    waiting = False
    while True:
        try:
            return engine.connect()
        except OperationalError as error:
            if time.monotonic() + RETRY_PAUSE_SECONDS >= deadline:
                logger.error(
                    "Could not connect to the database within %d seconds: %s. Nothing was changed.",
                    RETRY_SECONDS,
                    type(error).__name__,
                )
                return None
        except Exception as error:
            logger.error("Could not connect to the database: %s. Nothing was changed.", type(error).__name__)
            return None
        if not waiting:
            logger.info("The database is not reachable yet. Retrying for up to %d seconds.", RETRY_SECONDS)
            waiting = True
        time.sleep(RETRY_PAUSE_SECONDS)


def _release(conn: Connection) -> None:
    """Close the lock connection, which releases the lock. A failure must not replace the result of the run."""
    try:
        conn.close()
    except Exception as error:
        logger.warning("Could not close the lock connection cleanly: %s", type(error).__name__)


def _prepare_locked(engine: Engine, conn: Connection, script: ScriptDirectory) -> int:
    """Take the lock on ``conn``, then read the state of the database and act on it."""
    try:
        # Autocommit, so this connection never holds table locks that would block the migrations on their own one.
        conn.execution_options(isolation_level="AUTOCOMMIT")
        # Detached from the pool, so closing it ends the session and with it the session-level lock.
        conn.detach()
        conn.execute(select(func.pg_advisory_lock(LOCK_KEY)))
        heads = MigrationContext.configure(conn).get_current_heads()
        has_tables = not heads and not Base.metadata.tables.keys().isdisjoint(inspect(conn).get_table_names())
    except Exception as error:
        logger.error("Could not lock and inspect the database: %s. Nothing was changed.", type(error).__name__)
        return 1

    if has_tables:
        logger.error(
            "The database has Lang3s tables but no Alembic revision. Stamp it by hand with the revision that matches "
            "its schema, then run prepare again. Nothing was changed."
        )
        return 1
    if not heads:
        return _create(engine)

    revisions = [revision.revision for revision in script.walk_revisions()][::-1]
    if not set(heads) <= set(revisions):
        logger.error(
            "The database is at a revision this version of Lang3s does not know, so it belongs to a newer version. "
            "Nothing was changed."
        )
        return 1
    applied = {revision.revision for head in heads for revision in script.iterate_revisions(head, "base")}
    return _upgrade([revision for revision in revisions if revision not in applied])


def _create(engine: Engine) -> int:
    """Build the schema, load the ontology and stamp the head, all in one transaction."""
    step = "connect"
    try:
        with engine.begin() as conn:
            step = "ontology"
            push(conn)
            step = "stamp"
            stamp_head(conn)
            step = "commit"
    except Exception as error:
        log_push_error(step, error)
        return 1
    logger.info("Database created")
    return 0


def _upgrade(revisions: list[str]) -> int:
    """Apply ``revisions`` one at a time, so a failure can be tied to its revision and keeps the earlier ones."""
    for revision in revisions:
        try:
            command.upgrade(Config(str(ALEMBIC_INI)), revision)
        except Exception as error:
            logger.error(
                "Migration %s failed: %s. The migrations before it were kept, and the next run continues from there.",
                revision,
                type(error).__name__,
            )
            return 1
        logger.info("Applied migration %s", revision)
    logger.info("Database schema is up to date")
    return 0
