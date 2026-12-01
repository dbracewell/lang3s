"""Story 059-analytics-rebuild-from-postgres: ``RedisAsyncClient.lock`` exposes redis-py's distributed lock.

AC5: analytics rebuilds and annotation job publishes hold the same Redis lock. ``RedisAsyncClient.lock(name, timeout,
blocking_timeout=None)`` returns the ``redis.asyncio.lock.Lock`` of the underlying client, built with
``lock(name, timeout=timeout, blocking_timeout=blocking_timeout)``.

AC8: Redis is never contacted. The client is built through its public constructor with ``redis.asyncio.Redis``
patched to a mock, or to a real ``redis.asyncio.Redis`` that is never used for a command (building a lock does not
connect).
"""

from typing import Any
from unittest.mock import MagicMock

import pytest
import redis.asyncio as async_redis
from redis.asyncio.lock import Lock

from lang3s.core import redis as core_redis
from lang3s.core.redis import RedisAsyncClient

_REAL_REDIS = async_redis.Redis


def _client_with(monkeypatch: pytest.MonkeyPatch, underlying: object) -> RedisAsyncClient:
    """Build a ``RedisAsyncClient`` whose underlying ``redis.asyncio.Redis`` is ``underlying``."""
    monkeypatch.setattr(core_redis, "get_async_connection_pool", lambda: MagicMock(name="pool"))

    def fake_redis(*_args: Any, **_kwargs: Any) -> object:
        return underlying

    monkeypatch.setattr(core_redis.async_redis, "Redis", fake_redis)
    return RedisAsyncClient()


def test_ac5_lock_delegates_to_the_underlying_client(monkeypatch: pytest.MonkeyPatch):
    underlying = MagicMock()
    sentinel = object()
    underlying.lock.return_value = sentinel

    result = _client_with(monkeypatch, underlying).lock("analytics:lock", timeout=30, blocking_timeout=0)

    assert result is sentinel
    underlying.lock.assert_called_once_with("analytics:lock", timeout=30, blocking_timeout=0)


def test_ac5_lock_blocking_timeout_defaults_to_none(monkeypatch: pytest.MonkeyPatch):
    underlying = MagicMock()

    _client_with(monkeypatch, underlying).lock("analytics:lock", timeout=12.5)

    underlying.lock.assert_called_once_with("analytics:lock", timeout=12.5, blocking_timeout=None)


def test_ac5_lock_is_a_redis_py_async_lock_without_connecting(monkeypatch: pytest.MonkeyPatch):
    # A real redis.asyncio.Redis whose pool never connects: building a Lock sends no command.
    underlying = _REAL_REDIS(host="redis.invalid", port=1)

    lock = _client_with(monkeypatch, underlying).lock("analytics:lock", timeout=60, blocking_timeout=0)

    assert isinstance(lock, Lock)
    assert lock.name == "analytics:lock"
    assert lock.timeout == 60
    assert lock.blocking_timeout == 0
