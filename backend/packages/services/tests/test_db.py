import pytest

from lang3s.services.common.db import DatabaseSessionManager, SyncDatabaseSessionManager


@pytest.mark.anyio
async def test_async_database_session_manager_uninitialized_errors():
    manager = DatabaseSessionManager()
    assert not manager.is_initialized
    assert manager.is_current_loop()

    with pytest.raises(Exception, match="DatabaseSessionManager is not initialized"):
        await manager.close()

    with pytest.raises(Exception, match="DatabaseSessionManager is not initialized"):
        async with manager.connect():
            pass

    with pytest.raises(Exception, match="DatabaseSessionManager is not initialized"):
        async with manager.session():
            pass


def test_sync_database_session_manager_uninitialized_errors():
    manager = SyncDatabaseSessionManager()
    assert not manager.is_initialized

    with pytest.raises(Exception, match="DatabaseSessionManager is not initialized"):
        manager.close()

    with pytest.raises(Exception, match="DatabaseSessionManager is not initialized"):
        with manager.connect():
            pass

    with pytest.raises(Exception, match="DatabaseSessionManager is not initialized"):
        with manager.session():
            pass


@pytest.mark.anyio
async def test_async_database_session_manager_close_resets_bound_loop():
    from unittest.mock import AsyncMock

    manager = DatabaseSessionManager()
    manager._engine = AsyncMock()  # pyright: ignore[reportPrivateUsage]
    manager._session_maker = AsyncMock()  # pyright: ignore[reportPrivateUsage]
    manager._bound_loop = object()  # pyright: ignore[reportAttributeAccessIssue]

    await manager.close()
    assert manager._bound_loop is None  # pyright: ignore[reportPrivateUsage]
    assert manager.is_current_loop()


@pytest.mark.parametrize(
    ("db_url", "expected"),
    [
        ("postgresql://u:p@h/d", "postgresql+psycopg://u:p@h/d"),
        ("postgresql+asyncpg://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"),
        ("postgresql+psycopg://u:p@h/d", "postgresql+psycopg://u:p@h/d"),
    ],
    ids=["plain", "asyncpg", "already-psycopg"],
)
def test_sync_database_url_uses_the_psycopg_driver(db_url: str, expected: str):
    from lang3s.services.common.db import sync_database_url

    assert sync_database_url(db_url) == expected


def test_sync_database_session_manager_init_uses_a_psycopg_url(monkeypatch: pytest.MonkeyPatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from lang3s.services.common import db as common_db

    create_engine = MagicMock(name="create_engine")
    monkeypatch.setattr(common_db, "create_engine", create_engine)
    monkeypatch.setattr(
        common_db, "config", SimpleNamespace(require_database_url=lambda: "postgresql+asyncpg://u:p@h:5432/d")
    )
    manager = SyncDatabaseSessionManager()
    manager.init()
    create_engine.assert_called_once()
    assert create_engine.call_args.args[0] == "postgresql+psycopg://u:p@h:5432/d"
