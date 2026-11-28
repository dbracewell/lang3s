import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import BaseModel

from lang3s.core.redis import RedisAsyncClient, RedisClient


class Payload(BaseModel):
    value: int


def test_sync_client_serializes_and_validates_without_server():
    client = RedisClient.__new__(RedisClient)
    client._client = MagicMock()
    client._client.rpush.return_value = 1
    assert client.enqueue("jobs", Payload(value=3)) == 1
    queue, encoded = client._client.rpush.call_args.args
    assert queue == "jobs" and json.loads(encoded) == {"value": 3}
    client._client.lpop.return_value = b'{"value":3}'
    assert client.dequeue("jobs", model=Payload) == Payload(value=3)
    client._client.blpop.return_value = (b"jobs", b'[{"value":4}]')
    assert client.dequeue("jobs", timeout=2, model=Payload) == [Payload(value=4)]
    client._client.blpop.assert_called_once_with(["jobs"], 2)
    client._client.lpop.return_value = None
    assert client.dequeue("jobs") is None
    client.publish_message("events", {"ok": True})
    assert json.loads(client._client.publish.call_args.args[1]) == {"ok": True}
    client.close()
    client._client.close.assert_called_once()


def test_sync_client_enqueue_many_and_requeue_front():
    client = RedisClient.__new__(RedisClient)
    client._client = MagicMock()
    client._client.rpush.return_value = 2
    client._client.lpush.return_value = 2

    assert client.enqueue_many("jobs", []) == 0
    client._client.rpush.assert_not_called()

    assert client.enqueue_many("jobs", [Payload(value=1), Payload(value=2)]) == 2
    queue, p1, p2 = client._client.rpush.call_args.args
    assert queue == "jobs"
    assert json.loads(p1) == {"value": 1}
    assert json.loads(p2) == {"value": 2}

    assert client.requeue_front("jobs", []) == 0
    client._client.lpush.assert_not_called()

    assert client.requeue_front("jobs", [Payload(value=1), Payload(value=2)]) == 2
    queue, r1, r2 = client._client.lpush.call_args.args
    assert queue == "jobs"
    assert json.loads(r1) == {"value": 2}
    assert json.loads(r2) == {"value": 1}


@pytest.mark.anyio
async def test_async_client_serializes_and_validates_without_server():
    client = RedisAsyncClient.__new__(RedisAsyncClient)
    client._client = MagicMock()
    client._client.rpush = AsyncMock(return_value=1)
    client._client.lpop = AsyncMock(return_value=b'{"value":5}')
    client._client.blpop = AsyncMock(return_value=None)
    client._client.aclose = AsyncMock()
    assert await client.enqueue("jobs", Payload(value=5)) == 1
    assert json.loads(client._client.rpush.call_args.args[1]) == {"value": 5}
    assert await client.dequeue("jobs", model=Payload) == Payload(value=5)
    assert await client.dequeue("jobs", timeout=1) is None
    await client.close()
    client._client.aclose.assert_awaited_once()


@pytest.mark.anyio
async def test_async_client_enqueue_many_and_requeue_front():
    client = RedisAsyncClient.__new__(RedisAsyncClient)
    client._client = MagicMock()
    client._client.rpush = AsyncMock(return_value=2)
    client._client.lpush = AsyncMock(return_value=2)

    assert await client.enqueue_many("jobs", []) == 0
    client._client.rpush.assert_not_awaited()

    assert await client.enqueue_many("jobs", [Payload(value=10), Payload(value=20)]) == 2
    queue, p1, p2 = client._client.rpush.call_args.args
    assert queue == "jobs"
    assert json.loads(p1) == {"value": 10}
    assert json.loads(p2) == {"value": 20}

    assert await client.requeue_front("jobs", []) == 0
    client._client.lpush.assert_not_awaited()

    assert await client.requeue_front("jobs", [Payload(value=10), Payload(value=20)]) == 2
    queue, r1, r2 = client._client.lpush.call_args.args
    assert queue == "jobs"
    assert json.loads(r1) == {"value": 20}
    assert json.loads(r2) == {"value": 10}


# --- Story 034: timeout=0 is a non-blocking pop ---------------------------------------------------------------------


def test_sync_dequeue_zero_timeout_on_empty_queue_returns_none_without_blocking():
    client = RedisClient.__new__(RedisClient)
    client._client = MagicMock()
    client._client.lpop.return_value = None
    client._client.blpop.return_value = None

    assert client.dequeue("jobs", timeout=0) is None
    client._client.blpop.assert_not_called()
    client._client.lpop.assert_called_once_with("jobs")


def test_sync_dequeue_zero_timeout_with_item_returns_decoded_item():
    client = RedisClient.__new__(RedisClient)
    client._client = MagicMock()
    client._client.lpop.return_value = b'{"value":9}'
    client._client.blpop.return_value = None

    assert client.dequeue("jobs", timeout=0) == {"value": 9}
    assert client.dequeue("jobs", timeout=0, model=Payload) == Payload(value=9)
    client._client.blpop.assert_not_called()


@pytest.mark.anyio
async def test_async_dequeue_zero_timeout_on_empty_queue_returns_none_without_blocking():
    client = RedisAsyncClient.__new__(RedisAsyncClient)
    client._client = MagicMock()
    client._client.lpop = AsyncMock(return_value=None)
    client._client.blpop = AsyncMock(return_value=None)

    assert await client.dequeue("jobs", timeout=0) is None
    client._client.blpop.assert_not_awaited()
    client._client.lpop.assert_awaited_once_with("jobs")


@pytest.mark.anyio
async def test_async_dequeue_zero_timeout_with_item_returns_decoded_item():
    client = RedisAsyncClient.__new__(RedisAsyncClient)
    client._client = MagicMock()
    client._client.lpop = AsyncMock(return_value=b'{"value":9}')
    client._client.blpop = AsyncMock(return_value=None)

    assert await client.dequeue("jobs", timeout=0) == {"value": 9}
    assert await client.dequeue("jobs", timeout=0, model=Payload) == Payload(value=9)
    client._client.blpop.assert_not_awaited()


def test_sync_dequeue_positive_timeout_still_blocks_with_blpop():
    client = RedisClient.__new__(RedisClient)
    client._client = MagicMock()
    client._client.blpop.return_value = None

    assert client.dequeue("jobs", timeout=0.5) is None
    client._client.blpop.assert_called_once_with(["jobs"], 0.5)
    client._client.lpop.assert_not_called()


def test_sync_dequeue_float_zero_timeout_on_empty_queue_returns_none_without_blpop():
    client = RedisClient.__new__(RedisClient)
    client._client = MagicMock()
    client._client.lpop.return_value = None

    assert client.dequeue("jobs", timeout=0.0) is None
    client._client.blpop.assert_not_called()


@pytest.mark.anyio
async def test_async_dequeue_float_zero_timeout_on_empty_queue_returns_none_without_blpop():
    client = RedisAsyncClient.__new__(RedisAsyncClient)
    client._client = MagicMock()
    client._client.lpop = AsyncMock(return_value=None)
    client._client.blpop = AsyncMock(return_value=None)

    assert await client.dequeue("jobs", timeout=0.0) is None
    client._client.blpop.assert_not_awaited()


def test_sync_dequeue_negative_timeout_raises_value_error():
    client = RedisClient.__new__(RedisClient)
    client._client = MagicMock()

    with pytest.raises(ValueError):
        client.dequeue("jobs", timeout=-1)
    client._client.blpop.assert_not_called()
    client._client.lpop.assert_not_called()


@pytest.mark.anyio
async def test_async_dequeue_negative_timeout_raises_value_error():
    client = RedisAsyncClient.__new__(RedisAsyncClient)
    client._client = MagicMock()
    client._client.lpop = AsyncMock(return_value=None)
    client._client.blpop = AsyncMock(return_value=None)

    with pytest.raises(ValueError):
        await client.dequeue("jobs", timeout=-1)
    client._client.blpop.assert_not_awaited()
    client._client.lpop.assert_not_awaited()


@pytest.mark.anyio
async def test_async_dequeue_positive_timeout_still_blocks_with_blpop():
    client = RedisAsyncClient.__new__(RedisAsyncClient)
    client._client = MagicMock()
    client._client.lpop = AsyncMock(return_value=None)
    client._client.blpop = AsyncMock(return_value=None)

    assert await client.dequeue("jobs", timeout=0.5) is None
    client._client.blpop.assert_awaited_once_with(["jobs"], 0.5)
    client._client.lpop.assert_not_awaited()
