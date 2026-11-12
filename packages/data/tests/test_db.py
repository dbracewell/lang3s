import pytest
from lang3s.data.db import DatabaseSessionManager, SyncDatabaseSessionManager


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
