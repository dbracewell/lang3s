"""Alembic environment for the backend database.

The URL comes from ``config.require_database_url()`` and runs through the asyncpg driver. ``target_metadata`` is
``Base.metadata`` with every domain's models imported. Autogenerate skips the ``text_annotations`` partitions and
extension-owned objects (see ``lang3s.services.db.migrations_support``). Logging is left to ``lang3s.core``.
"""

import asyncio

from alembic import context
from lang3s.services.common.base_model import Base
from lang3s.services.common.db import async_database_url
from lang3s.services.db import import_models
from lang3s.services.db.migrations_support import extension_owned_relations, make_include_object
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from lang3s.core import config as settings

import_models()
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Emit the migration SQL without a database. Extension-owned objects can't be looked up, so only the partitions
    are filtered."""
    context.configure(
        url=async_database_url(settings.require_database_url()),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=make_include_object(set()),
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Run the migrations on ``connection``. No SQL may run before ``context.configure``: on an autobegin connection
    Alembic would treat that transaction as external and never commit. The extension-owned lookup is therefore lazy
    and only runs when autogenerate first calls ``include_object``."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=make_include_object(lambda: extension_owned_relations(connection)),
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    engine = create_async_engine(async_database_url(settings.require_database_url()))
    try:
        async with engine.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await engine.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
