from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING, Any

import redis
import redis.asyncio as async_redis
from pydantic import BaseModel
from redis.asyncio import ConnectionPool
from redis.asyncio.client import PubSub
from redis.asyncio.retry import Retry as AsyncRetry
from redis.backoff import ExponentialBackoff
from redis.retry import Retry

if TYPE_CHECKING:
    from redis.client import PubSub

from lang3s.core import config

_global_async_connection_pool = None
_global_sync_connection_pool = None
_lock = threading.Lock()


def get_async_connection_pool() -> ConnectionPool:
    global _global_async_connection_pool
    _lock.acquire()
    try:
        if not _global_async_connection_pool:
            _global_async_connection_pool = async_redis.ConnectionPool(
                host=config.redis_host,
                health_check_interval=30,
                retry_on_timeout=True,
                retry=AsyncRetry(ExponentialBackoff(cap=10, base=1), 3),
            )
    finally:
        _lock.release()
    return _global_async_connection_pool


def get_sync_connection_pool() -> redis.ConnectionPool:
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


def _objectify(item: Any) -> str:
    if hasattr(item, "model_dump_json"):
        return item.model_dump()
    return item


def _create_json_payload(item: Any) -> Any:
    if isinstance(item, list) or isinstance(item, set):
        return json.dumps([_objectify(i) for i in item])
    elif hasattr(item, "model_dump_json"):
        return item.model_dump_json()
    else:
        return json.dumps(item)


class RedisAsyncClient:
    def __init__(self):
        self._client = async_redis.Redis(connection_pool=get_async_connection_pool())

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()

    async def flush_all(self):
        await self._client.flushall()

    async def enqueue(self, queue_name: str, item: Any) -> int:
        return await self._client.rpush(queue_name, _create_json_payload(item))

    async def queue_length(self, queue_name: str) -> int:
        return await self._client.llen(queue_name)

    async def dequeue(
        self,
        queue_name: str,
        timeout: float | None = None,
        model: type[BaseModel] | None = None,
    ) -> Any:
        item = None
        if timeout:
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
        return await self._client.publish(channel, _create_json_payload(message))

    async def subscribe(self, channel: str) -> PubSub:
        p = self._client.pubsub()
        await p.subscribe(channel)
        return p

    async def close(self) -> None:
        await self._client.close()


class RedisClient(object):
    def __init__(self):
        self._client = redis.Redis(connection_pool=get_sync_connection_pool())

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def flush_all(self):
        self._client.flushall()

    def enqueue(self, queue_name: str, item: Any) -> int:
        return self._client.rpush(queue_name, _create_json_payload(item))

    def queue_length(self, queue_name: str) -> int:
        return self._client.llen(queue_name)

    def dequeue(
        self,
        queue_name: str,
        timeout: float | None = None,
        model: type[BaseModel] | None = None,
    ) -> Any:
        item = None
        if timeout:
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

    def publish_message(self, channel: str, message: Any) -> int:
        return self._client.publish(channel, _create_json_payload(message))

    def subscribe(self, channel: str) -> PubSub:
        p = self._client.pubsub()
        p.subscribe(channel)
        return p

    def close(self) -> None:
        self._client.close()
