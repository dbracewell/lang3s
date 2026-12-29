"""Synchronous and asynchronous Redis client interfaces and connection pooling.

Provides managed connection pools with automatic health checking and exponential backoff,
along with higher-level client abstractions (`RedisClient` and `RedisAsyncClient`) for
JSON message queuing, dequeuing with optional Pydantic model deserialization/validation,
and publish/subscribe communication.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

import redis
import redis.asyncio as async_redis
from pydantic import BaseModel
from redis.asyncio import ConnectionPool as AsyncConnectionPool
from redis.asyncio.client import PubSub as AsyncPubSub
from redis.asyncio.lock import Lock as AsyncLock
from redis.asyncio.retry import Retry as AsyncRetry
from redis.backoff import ExponentialBackoff, NoBackoff
from redis.lock import Lock
from redis.retry import Retry

if TYPE_CHECKING:
    from redis.client import Pipeline, PubSub

from lang3s.core import config

# Thread-safe global singletons for connection pools
_async_connection_pools: WeakKeyDictionary[asyncio.AbstractEventLoop, AsyncConnectionPool] = WeakKeyDictionary()
_global_async_connection_pool: AsyncConnectionPool | None = None
_global_sync_connection_pool: redis.ConnectionPool | None = None
_lock = threading.Lock()


def get_async_connection_pool() -> AsyncConnectionPool:
    """Return the lazily initialized asynchronous Redis connection pool for the current loop.

    Configured with a 30-second health check interval and an exponential backoff
    retry policy (up to 3 retries capped at 10 seconds).

    Returns:
        An asynchronous Redis ConnectionPool bound to the current event loop.
    """
    global _global_async_connection_pool
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    with _lock:
        if loop is not None:
            pool = _async_connection_pools.get(loop)
            if pool is None:
                pool = async_redis.ConnectionPool(
                    host=config.redis_host,
                    health_check_interval=30,
                    retry_on_timeout=True,
                    retry=AsyncRetry(ExponentialBackoff(cap=10, base=1), 3),
                )
                _async_connection_pools[loop] = pool
            return pool

        if not _global_async_connection_pool:
            _global_async_connection_pool = async_redis.ConnectionPool(
                host=config.redis_host,
                health_check_interval=30,
                retry_on_timeout=True,
                retry=AsyncRetry(ExponentialBackoff(cap=10, base=1), 3),
            )
        return _global_async_connection_pool


def get_sync_connection_pool() -> redis.ConnectionPool:
    """Return the lazily initialized shared synchronous Redis connection pool.

    Configured with a 30-second health check interval and an exponential backoff
    retry policy (up to 3 retries capped at 10 seconds).

    Returns:
        The process-wide synchronous Redis ConnectionPool.
    """
    global _global_sync_connection_pool
    _lock.acquire()
    try:
        if not _global_sync_connection_pool:
            _global_sync_connection_pool = redis.ConnectionPool(
                host=config.redis_host,
                health_check_interval=30,
                retry_on_timeout=True,
                retry=Retry(ExponentialBackoff(cap=10, base=1), 3),
            )
    finally:
        _lock.release()
    return _global_sync_connection_pool


def _objectify(item: Any) -> Any:
    """Convert an object or Pydantic model into a JSON-serializable structure.

    Args:
        item: Object to prepare for serialization.

    Returns:
        JSON-serializable representation of `item`.
    """
    if hasattr(item, "model_dump"):
        return item.model_dump()
    if isinstance(item, dict):
        return {k: _objectify(v) for k, v in item.items()}
    if isinstance(item, (list, tuple, set)):
        return [_objectify(i) for i in item]
    return item


def _create_json_payload(item: Any) -> str:
    """Serialize an item, sequence, or Pydantic model into a JSON string payload.

    Args:
        item: The data to serialize.

    Returns:
        A UTF-8 JSON-encoded string.
    """
    if hasattr(item, "model_dump_json"):
        # Leverage native Pydantic V2 high-performance JSON serialization
        return item.model_dump_json()
    return json.dumps(_objectify(item))


class RedisAsyncClient:
    """Asynchronous JSON-backed queue and pub/sub client for Redis.

    Wraps `redis.asyncio` with transparent JSON serialization, Pydantic validation,
    and async context manager support.
    """

    def __init__(self) -> None:
        """Initialize the client using the shared asynchronous connection pool."""
        self._client = async_redis.Redis(connection_pool=get_async_connection_pool())

    async def __aenter__(self) -> "RedisAsyncClient":
        """Enter the async context manager."""
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Exit the async context manager and close the client connection."""
        await self.close()

    async def ping(self) -> None:
        """Check that the server responds; raises a ``redis.exceptions.RedisError`` when it does not."""
        await self._client.ping()  # type: ignore[misc]

    async def flush_all(self) -> None:
        """Delete all keys across all Redis databases on the connected server."""
        await self._client.flushall()

    async def enqueue(self, queue_name: str, item: Any) -> int:
        """Push a JSON-encoded item onto the tail of a named queue (RPUSH).

        Args:
            queue_name: Target Redis list key name.
            item: Data item or Pydantic model to enqueue.

        Returns:
            The integer length of the queue after the push operation.
        """
        return await self._client.rpush(queue_name, _create_json_payload(item))

    async def enqueue_many(self, queue_name: str, items: Sequence[Any]) -> int:
        """Push multiple JSON-encoded items onto the tail of a named queue (RPUSH).

        Args:
            queue_name: Target Redis list key name.
            items: Sequence of data items or Pydantic models to enqueue.

        Returns:
            The integer length of the queue after the push operation, or 0 if `items` is empty.
        """
        if not items:
            return 0
        payloads = [_create_json_payload(item) for item in items]
        return await self._client.rpush(queue_name, *payloads)

    async def requeue_front(self, queue_name: str, items: Sequence[Any]) -> int:
        """Push JSON-encoded items back onto the head of a named queue preserving FIFO order (LPUSH).

        Args:
            queue_name: Target Redis list key name.
            items: Sequence of data items or Pydantic models to prepend in order.

        Returns:
            The integer length of the queue after the push operation, or 0 if `items` is empty.
        """
        if not items:
            return 0
        payloads = [_create_json_payload(item) for item in reversed(items)]
        return await self._client.lpush(queue_name, *payloads)

    async def queue_length(self, queue_name: str) -> int:
        """Return the current number of elements in the specified queue (LLEN).

        Args:
            queue_name: Redis list key name.

        Returns:
            The number of items currently in the queue.
        """
        return await self._client.llen(queue_name)

    async def dequeue(
        self,
        queue_name: str,
        timeout: float | None = None,
        model: type[BaseModel] | None = None,
    ) -> Any:
        """Pop and decode an item from the head of the queue (LPOP / BLPOP).

        Supports optional blocking timeout and automatic deserialization into a Pydantic model.

        Args:
            queue_name: Redis list key name.
            timeout: Blocking timeout in seconds. `None` or `0` performs a non-blocking `lpop` that returns
                None immediately when the queue is empty. A value > 0 uses `blpop` and blocks up to that many
                seconds.
            model: Optional Pydantic model class to validate and instantiate from the JSON data.

        Returns:
            The deserialized Python object, instantiated Pydantic model (or list of models),
            or None if the queue is empty or the timeout expired.
        """
        if timeout is not None and timeout < 0:
            raise ValueError("timeout must be non-negative")
        item = None
        if timeout is not None and timeout > 0:
            r = await self._client.blpop([queue_name], timeout)
            if r:
                _, item = r
        else:
            item = await self._client.lpop(queue_name)

        if item:
            obj = json.loads(item)
            if model:
                if isinstance(obj, list):
                    return [model.model_validate(o) for o in obj]
                return model.model_validate(obj)
            return obj
        return None

    async def publish_message(self, channel: str, message: Any) -> int:
        """Publish a JSON-encoded message to a pub/sub channel.

        Args:
            channel: Destination channel name.
            message: Data or model to serialize and broadcast.

        Returns:
            The number of active subscribers that received the message.
        """
        return await self._client.publish(channel, _create_json_payload(message))

    async def subscribe(self, channel: str) -> AsyncPubSub:
        """Subscribe to a pub/sub channel and return the PubSub listener handle.

        Args:
            channel: Channel name to subscribe to.

        Returns:
            The active `redis.asyncio.client.PubSub` instance.
        """
        p = self._client.pubsub()
        await p.subscribe(channel)
        return p

    def lock(self, name: str, timeout: float, blocking_timeout: float | None = None) -> AsyncLock:
        """Build a distributed lock on the key ``name`` (redis-py's ``redis.asyncio.lock.Lock``).

        Building the lock sends no command; acquire it with ``await lock.acquire()`` or ``async with lock``.

        Args:
            name: Redis key of the lock.
            timeout: Seconds after which the lock expires unless extended.
            blocking_timeout: Most seconds ``acquire`` waits; ``None`` waits indefinitely and ``0`` does not wait.

        Returns:
            The lock, not yet acquired.
        """
        return self._client.lock(name, timeout=timeout, blocking_timeout=blocking_timeout)

    async def sadd(self, key: str, *values: str) -> int:
        """Add one or more string members to a Redis set."""
        if not values:
            return 0
        return int(await self._client.sadd(key, *values))  # type: ignore[misc]

    async def smembers(self, key: str) -> set[str]:
        """Return all string members of a Redis set."""
        raw = await self._client.smembers(key)  # type: ignore[misc]
        return {m.decode("utf-8") if isinstance(m, bytes) else str(m) for m in raw}

    async def expire(self, key: str, seconds: int) -> bool:
        """Set a time-to-live in seconds on a Redis key."""
        return bool(await self._client.expire(key, seconds))

    async def delete(self, *keys: str) -> int:
        """Delete one or more Redis keys."""
        if not keys:
            return 0
        return int(await self._client.delete(*keys))

    async def close(self) -> None:
        """Close the underlying client connection."""
        await self._client.aclose()


class RedisClient:
    """Synchronous JSON-backed queue and pub/sub client for Redis.

    Wraps `redis.Redis` with transparent JSON serialization, Pydantic validation,
    and synchronous context manager support.
    """

    def __init__(self, *, retry: bool = True) -> None:
        """Initialize the client using the shared synchronous connection pool.

        Args:
            retry: Whether a command that cannot reach the server is repeated for several seconds before it raises.
                With ``False``, the client has its own connections with the same settings, and raises at once.
        """
        pool = get_sync_connection_pool()
        if retry:
            self._client = redis.Redis(connection_pool=pool)
        else:
            settings = {**pool.connection_kwargs, "retry": Retry(NoBackoff(), 0)}
            # from_pool: closing the client also closes these connections.
            self._client = redis.Redis.from_pool(
                redis.ConnectionPool(connection_class=pool.connection_class, **settings)
            )

    def __enter__(self) -> "RedisClient":
        """Enter the synchronous context manager."""
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Exit the synchronous context manager and close the client connection."""
        self.close()

    def flush_all(self) -> None:
        """Delete all keys across all Redis databases on the connected server."""
        self._client.flushall()

    def enqueue(self, queue_name: str, item: Any) -> int:
        """Push a JSON-encoded item onto the tail of a named queue (RPUSH).

        Args:
            queue_name: Target Redis list key name.
            item: Data item or Pydantic model to enqueue.

        Returns:
            The integer length of the queue after the push operation.
        """
        return self._client.rpush(queue_name, _create_json_payload(item))

    def enqueue_many(self, queue_name: str, items: Sequence[Any]) -> int:
        """Push multiple JSON-encoded items onto the tail of a named queue (RPUSH).

        Args:
            queue_name: Target Redis list key name.
            items: Sequence of data items or Pydantic models to enqueue.

        Returns:
            The integer length of the queue after the push operation, or 0 if `items` is empty.
        """
        if not items:
            return 0
        payloads = [_create_json_payload(item) for item in items]
        return self._client.rpush(queue_name, *payloads)

    def requeue_front(self, queue_name: str, items: Sequence[Any]) -> int:
        """Push JSON-encoded items back onto the head of a named queue preserving FIFO order (LPUSH).

        Args:
            queue_name: Target Redis list key name.
            items: Sequence of data items or Pydantic models to prepend in order.

        Returns:
            The integer length of the queue after the push operation, or 0 if `items` is empty.
        """
        if not items:
            return 0
        payloads = [_create_json_payload(item) for item in reversed(items)]
        return self._client.lpush(queue_name, *payloads)

    def queue_length(self, queue_name: str) -> int:
        """Return the current number of elements in the specified queue (LLEN).

        Args:
            queue_name: Redis list key name.

        Returns:
            The number of items currently in the queue.
        """
        return self._client.llen(queue_name)

    def dequeue(
        self,
        queue_name: str,
        timeout: float | None = None,
        model: type[BaseModel] | None = None,
    ) -> Any:
        """Pop and decode an item from the head of the queue (LPOP / BLPOP).

        Supports optional blocking timeout and automatic deserialization into a Pydantic model.

        Args:
            queue_name: Redis list key name.
            timeout: Blocking timeout in seconds. `None` or `0` performs a non-blocking `lpop` that returns
                None immediately when the queue is empty. A value > 0 uses `blpop` and blocks up to that many
                seconds.
            model: Optional Pydantic model class to validate and instantiate from the JSON data.

        Returns:
            The deserialized Python object, instantiated Pydantic model (or list of models),
            or None if the queue is empty or the timeout expired.
        """
        if timeout is not None and timeout < 0:
            raise ValueError("timeout must be non-negative")
        item = None
        if timeout is not None and timeout > 0:
            r = self._client.blpop([queue_name], timeout)
            if r:
                _, item = r
        else:
            item = self._client.lpop(queue_name)

        if item:
            obj = json.loads(item)
            if model:
                if isinstance(obj, list):
                    return [model.model_validate(o) for o in obj]
                return model.model_validate(obj)
            return obj
        return None

    def move_message(self, source: str, target: str, timeout: float) -> bytes | None:
        """Move the message at the head of ``source`` to the tail of ``target`` in one atomic step (BLMOVE).

        Args:
            source: Redis list key to take from.
            target: Redis list key to append to.
            timeout: Most seconds to wait for a message. Must be positive.

        Returns:
            The message as stored (JSON), or None if ``source`` stayed empty.
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        # Redis accepts fractions of a second, but redis-py declares an int.
        return self._client.blmove(source, target, timeout, "LEFT", "RIGHT")  # type: ignore[arg-type, return-value]

    def move_message_back(self, source: str, target: str) -> bool:
        """Move the message at the tail of ``source`` to the head of ``target`` in one atomic step (LMOVE).

        Undoes ``move_message(target, source)``. Repeated until it returns False, it puts all messages back in order.

        Returns:
            Whether there was a message to move.
        """
        return self._client.lmove(source, target, "RIGHT", "LEFT") is not None

    def remove_message(self, queue_name: str, message: bytes) -> int:
        """Remove every copy of ``message``, given as stored, from a queue (LREM). Returns how many there were."""
        return self._client.lrem(queue_name, 0, message)  # type: ignore[arg-type, return-value]

    def read_messages(self, queue_name: str) -> list[bytes]:
        """Return all messages of a queue as stored (JSON), from head to tail, and leave them there (LRANGE)."""
        return self._client.lrange(queue_name, 0, -1)  # type: ignore[return-value]

    def increment(self, key: str, field: str) -> int:
        """Add 1 to a counter in the hash ``key`` and return its new value (HINCRBY). A new counter starts at 0."""
        return self._client.hincrby(key, field, 1)  # type: ignore[return-value]

    def delete(self, *keys: str) -> int:
        """Delete one or more Redis keys and return how many existed."""
        return self._client.delete(*keys) if keys else 0  # type: ignore[return-value]

    def transaction[T](self, func: Callable[[Pipeline], T], *watched_keys: str) -> T:
        """Run ``func``'s commands as one transaction (WATCH, MULTI, EXEC).

        ``func`` first reads from the pipeline it is given, then calls ``multi()`` and adds the commands that are to
        be executed together. It is called again when a watched key changed in the meantime, and also when the
        connection broke during EXEC. The transaction may have been executed then, so ``func`` must look for that.

        Args:
            func: Builds the transaction. If it does not call ``multi()``, nothing is changed.
            *watched_keys: Keys that must not change between ``func``'s reads and its commands. At least one.

        Returns:
            What ``func`` returned.
        """
        return self._client.transaction(func, *watched_keys, value_from_callable=True)  # type: ignore[arg-type, return-value]

    def lock(self, name: str, timeout: float) -> Lock:
        """Build a distributed lock on the key ``name``, which any thread of this process may extend and release.

        Args:
            name: Redis key of the lock.
            timeout: Seconds after which the lock expires unless extended.

        Returns:
            The lock, not yet acquired.
        """
        return self._client.lock(name, timeout=timeout, thread_local=False)

    def release_abandoned_lock(self, name: str, token_prefix: str) -> bool:
        """Delete the lock on the key ``name`` if its token starts with ``token_prefix``.

        For locks whose holder died: only call it when no process that uses such tokens is running.

        Returns:
            Whether there was such a lock.
        """

        def release(pipe: Pipeline) -> bool:
            token = pipe.get(name)
            if not isinstance(token, bytes) or not token.startswith(token_prefix.encode()):
                return False
            pipe.multi()
            pipe.delete(name)
            return True

        return self.transaction(release, name)

    def publish_message(self, channel: str, message: Any) -> int:
        """Publish a JSON-encoded message to a pub/sub channel.

        Args:
            channel: Destination channel name.
            message: Data or model to serialize and broadcast.

        Returns:
            The number of active subscribers that received the message.
        """
        return self._client.publish(channel, _create_json_payload(message))

    def subscribe(self, channel: str) -> PubSub:
        """Subscribe to a channel and return its pub/sub object.

        Args:
            channel: Channel name to subscribe to.

        Returns:
            The active `redis.client.PubSub` object.
        """
        p = self._client.pubsub()
        p.subscribe(channel)
        return p

    def close(self) -> None:
        """Close the underlying client connection."""
        self._client.close()
