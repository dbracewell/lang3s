import asyncio
import re
from contextlib import asynccontextmanager, contextmanager
from typing import Optional, Type

from sqlalchemy import Engine, create_engine
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session, sessionmaker

from lang3s.core import config


def sync_database_url(db_url: str) -> str:
    """Rewrite a ``postgresql`` URL to use the sync psycopg driver."""
    if "postgresql+psycopg:" not in db_url:
        db_url = re.sub(r"^postgresql(\+[^:]+)?:", "postgresql+psycopg:", db_url)
    return db_url


def async_database_url(db_url: str) -> str:
    """Rewrite a ``postgresql`` URL to use the asyncpg driver."""
    return re.sub(r"^postgresql(\+[^:]+)?:", "postgresql+asyncpg:", db_url)


class DatabaseSessionManager:
    def __init__(self) -> None:
        self._engine: Optional[AsyncEngine] = None
        self._session_maker: Optional[async_sessionmaker[AsyncSession]] = None
        self._bound_loop = None

    def init(self):
        if self._engine is None:
            self._bound_loop = asyncio.get_running_loop()
            self._engine = create_async_engine(async_database_url(config.require_database_url()))
        if self._session_maker is None:
            self._session_maker = async_sessionmaker(
                expire_on_commit=False,
                bind=self._engine,
            )

    def is_current_loop(self) -> bool:
        """Check if the current executing loop matches the DB loop."""
        if self._bound_loop is None:
            return True

        try:
            return asyncio.get_running_loop() is self._bound_loop
        except RuntimeError:
            return False

    @property
    def is_initialized(self) -> bool:
        return self._engine is not None

    async def close(self) -> None:
        if self._engine is None:
            raise Exception("DatabaseSessionManager is not initialized")
        await self._engine.dispose()

        self._engine = None
        self._session_maker = None
        self._bound_loop = None

    @asynccontextmanager
    async def connect(self):
        if self._engine is None:
            raise Exception("DatabaseSessionManager is not initialized")

        async with self._engine.begin() as connection:
            yield connection

    @asynccontextmanager
    async def session(self):
        if self._session_maker is None:
            raise Exception("DatabaseSessionManager is not initialized")

        session = self._session_maker()
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


class SyncDatabaseSessionManager:
    def __init__(self) -> None:
        self._engine: Optional[Engine] = None
        self._session_maker: Optional[sessionmaker[Session]] = None

    def init(self):
        if self._engine is None:
            self._engine = create_engine(sync_database_url(config.require_database_url()))
        if self._session_maker is None:
            self._session_maker = sessionmaker(
                expire_on_commit=False,
                bind=self._engine,
            )

    @property
    def is_initialized(self) -> bool:
        return self._engine is not None

    def close(self) -> None:
        if self._engine is None:
            raise Exception("DatabaseSessionManager is not initialized")
        self._engine.dispose()

        self._engine = None
        self._session_maker = None
        self._bound_loop = None

    @contextmanager
    def connect(self):
        if self._engine is None:
            raise Exception("DatabaseSessionManager is not initialized")

        with self._engine.begin() as connection:
            yield connection

    @contextmanager
    def session(self):
        if self._session_maker is None:
            raise Exception("DatabaseSessionManager is not initialized")

        session = self._session_maker()
        try:
            yield session
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


session_manager = DatabaseSessionManager()
sync_session_manager = SyncDatabaseSessionManager()


async def get_db_session():
    session_manager.init()
    async with session_manager.session() as session:
        yield session


@contextmanager
def sync_db_session(autocommit: bool = False):
    sync_session_manager.init()
    with sync_session_manager.session() as session:
        yield session
        if autocommit:
            session.commit()


@asynccontextmanager
async def async_db_session(autocommit: bool = False):
    is_temp = not session_manager.is_current_loop()
    temp = DatabaseSessionManager() if is_temp else session_manager
    temp.init()
    try:
        async with temp.session() as session:
            yield session
            if autocommit:
                await session.commit()
    finally:
        if is_temp:
            await temp.close()


async def drop_indexes[T](
    table: Type[T],
    indexes: list[str],
):
    async with async_db_session() as session:
        indexes_set = set(indexes)
        conn = await session.connection()
        for index in table.__table__.indexes:  # type: ignore
            if index.name in indexes_set:
                await conn.run_sync(lambda c, idx=index: idx.drop(c, checkfirst=True))
        await session.commit()


async def create_indexes[T](
    table: Type[T],
    indexes: list[str],
):
    async with async_db_session() as session:
        indexes_set = set(indexes)
        conn = await session.connection()
        for index in table.__table__.indexes:  # type: ignore
            if index.name in indexes_set:
                await conn.run_sync(lambda c, idx=index: idx.create(c, checkfirst=True))
        await session.commit()
