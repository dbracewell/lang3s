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
