"""Story 034: events read from a Redis queue keep their type.

These tests run the real serializer path (`_create_json_payload` -> `json.loads` -> `_reconstruct_event`) by plugging an
in-memory fake of the Redis list commands into real `RedisClient` / `RedisAsyncClient` instances. No network is used.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import defaultdict, deque
from typing import Any

import pytest
from pydantic import BaseModel

from lang3s.core.parallel.core import Event, JobCompleteEvent, RedisQueueSource, StopEvent
from lang3s.core.redis import RedisAsyncClient, RedisClient


class _FakeRedisLists:
    """Thread-safe in-memory stand-in for the Redis list commands the clients use."""

    def __init__(self) -> None:
        self._lists: dict[str, deque[bytes]] = defaultdict(deque)
        self._cond = threading.Condition()

    @staticmethod
    def _encode(value: Any) -> bytes:
        return value if isinstance(value, bytes) else str(value).encode()

    def rpush(self, name: str, *values: Any) -> int:
        with self._cond:
            self._lists[name].extend(self._encode(v) for v in values)
            self._cond.notify_all()
            return len(self._lists[name])

    def lpush(self, name: str, *values: Any) -> int:
        with self._cond:
            for v in values:
                self._lists[name].appendleft(self._encode(v))
            self._cond.notify_all()
            return len(self._lists[name])

    def lpop(self, name: str) -> bytes | None:
        with self._cond:
            items = self._lists[name]
            return items.popleft() if items else None

    def llen(self, name: str) -> int:
        with self._cond:
            return len(self._lists[name])

    def blpop(self, keys: list[str], timeout: float = 0) -> tuple[bytes, bytes] | None:
        # Real Redis blocks forever when timeout is 0. The fake returns at once so a bug surfaces as a failed
        # assertion rather than a hung test run.
        deadline = time.monotonic() + (timeout or 0)
        with self._cond:
            while True:
                for key in keys:
                    if self._lists[key]:
                        return key.encode(), self._lists[key].popleft()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._cond.wait(remaining)

    def close(self) -> None:
        pass


class _FakeAsyncRedisLists:
    """Async facade over the same in-memory lists."""

    def __init__(self, store: _FakeRedisLists) -> None:
        self._store = store

    async def rpush(self, name: str, *values: Any) -> int:
        return self._store.rpush(name, *values)

    async def lpush(self, name: str, *values: Any) -> int:
        return self._store.lpush(name, *values)

    async def lpop(self, name: str) -> bytes | None:
        return self._store.lpop(name)

    async def llen(self, name: str) -> int:
        return self._store.llen(name)

    async def blpop(self, keys: list[str], timeout: float = 0) -> tuple[bytes, bytes] | None:
        deadline = time.monotonic() + (timeout or 0)
        while True:
            for key in keys:
                item = self._store.lpop(key)
                if item is not None:
                    return key.encode(), item
            if time.monotonic() >= deadline:
                return None
            await asyncio.sleep(0.01)

    async def aclose(self) -> None:
        pass


def _make_source(workers: int = 1, payload_model: type[BaseModel] | None = None) -> RedisQueueSource[Any]:
    store = _FakeRedisLists()
    sync_client = RedisClient.__new__(RedisClient)
    sync_client._client = store  # type: ignore[assignment]
    async_client = RedisAsyncClient.__new__(RedisAsyncClient)
    async_client._client = _FakeAsyncRedisLists(store)  # type: ignore[assignment]

    source: RedisQueueSource[Any] = RedisQueueSource.__new__(RedisQueueSource)
    source._workers = workers
    source.queue_name = "events"
    source._payload_model = payload_model
    source._queue = sync_client
    source._async_queue = async_client
    return source


class Foo(BaseModel):
    foo: int


class Unrelated(BaseModel):
    x: int


# --- AC1: JobCompleteEvent round trip -------------------------------------------------------------------------------


def test_job_complete_event_round_trips_as_job_complete_event():
    source = _make_source()
    source.put(JobCompleteEvent(job_id=7))

    result = source.get(timeout=1)

    assert isinstance(result, JobCompleteEvent)
    assert not isinstance(result, StopEvent)
    assert result.job_id == 7


def test_job_complete_broadcast_round_trips_for_every_worker():
    source = _make_source(workers=3)
    source.job_complete(11)

    results = [source.get(timeout=1) for _ in range(3)]

    assert all(isinstance(r, JobCompleteEvent) for r in results)
    assert [r.job_id for r in results] == [11, 11, 11]  # type: ignore[attr-defined]


@pytest.mark.anyio
async def test_job_complete_event_round_trips_as_job_complete_event_async():
    source = _make_source()
    await source.put_async(JobCompleteEvent(job_id=7))

    result = await source.get_async(timeout=1)

    assert isinstance(result, JobCompleteEvent)
    assert not isinstance(result, StopEvent)
    assert result.job_id == 7


def test_threading_manager_runs_on_job_complete_and_keeps_workers_running():
    from lang3s.core.parallel.thread import ThreadingManager

    source = _make_source(workers=2)
    for i in (1, 2):
        source.put(Event(payload=i))
    source.job_complete(5)
    for i in (3, 4):
        source.put(Event(payload=i))
    source.stop()

    completed: list[JobCompleteEvent] = []

    def worker(ev: Event[int]) -> Event[int]:
        assert ev.payload is not None
        return Event(payload=ev.payload * 10)

    with ThreadingManager(workers=2) as manager:
        results = [r.payload for r in manager.imap(worker, source, on_job_complete=completed.append) if r is not None]

    assert [ev.job_id for ev in completed] == [5]
    assert sorted(results) == [10, 20, 30, 40]


@pytest.mark.anyio
async def test_async_manager_runs_on_job_complete_and_keeps_workers_running():
    from lang3s.core.parallel.asyncm import AsyncManager

    source = _make_source(workers=2)
    for i in (1, 2):
        await source.put_async(Event(payload=i))
    await source.job_complete_async(5)
    for i in (3, 4):
        await source.put_async(Event(payload=i))
    await source.stop_async()

    completed: list[JobCompleteEvent] = []

    async def worker(ev: Event[int]) -> Event[int]:
        assert ev.payload is not None
        return Event(payload=ev.payload * 10)

    async def on_complete(ev: JobCompleteEvent) -> None:
        completed.append(ev)

    manager = AsyncManager(workers=2)
    results = [r.payload async for r in manager.imap(worker, source, on_job_complete=on_complete) if r is not None]

    assert [ev.job_id for ev in completed] == [5]
    assert sorted(results) == [10, 20, 30, 40]


# --- AC2: StopEvent round trip --------------------------------------------------------------------------------------


def test_stop_event_round_trips_as_stop_event():
    source = _make_source()
    source.put(StopEvent())

    result = source.get(timeout=1)

    assert isinstance(result, StopEvent)
    assert result.is_terminated is True


@pytest.mark.anyio
async def test_stop_event_round_trips_as_stop_event_async():
    source = _make_source(payload_model=Foo)
    await source.put_async(StopEvent())

    result = await source.get_async(timeout=1)

    assert isinstance(result, StopEvent)


# --- AC3: plain Event with dict payload -----------------------------------------------------------------------------


def _assert_plain_event(result: Any) -> None:
    assert isinstance(result, Event)
    assert not isinstance(result, StopEvent)
    assert not isinstance(result, JobCompleteEvent)
    assert result.is_terminated is False


def test_event_with_dict_payload_round_trips_without_payload_model():
    source = _make_source()
    source.put(Event(payload={"foo": 1}))

    result = source.get(timeout=1)

    _assert_plain_event(result)
    assert result.payload == {"foo": 1}


def test_event_with_dict_payload_round_trips_with_non_matching_payload_model():
    source = _make_source(payload_model=Unrelated)
    source.put(Event(payload={"foo": 1}))

    result = source.get(timeout=1)

    _assert_plain_event(result)
    assert result.payload == {"foo": 1}


def test_event_with_dict_payload_round_trips_with_matching_payload_model():
    source = _make_source(payload_model=Foo)
    source.put(Event(payload={"foo": 1}))

    result = source.get(timeout=1)

    _assert_plain_event(result)
    assert isinstance(result.payload, Foo)
    assert result.payload.foo == 1


@pytest.mark.anyio
async def test_event_with_dict_payload_round_trips_async():
    source = _make_source()
    await source.put_async(Event(payload={"foo": 1}))

    result = await source.get_async(timeout=1)

    _assert_plain_event(result)
    assert result.payload == {"foo": 1}


# --- AC4: raw dict without the event envelope -----------------------------------------------------------------------


def test_raw_dict_without_envelope_reads_back_as_event_without_payload_model():
    source = _make_source()
    source._queue.enqueue("events", {"foo": 1})

    result = source.get(timeout=1)

    _assert_plain_event(result)
    assert result.payload == {"foo": 1}


def test_raw_dict_without_envelope_reads_back_as_event_with_non_matching_payload_model():
    source = _make_source(payload_model=Unrelated)
    source._queue.enqueue("events", {"foo": 1})

    result = source.get(timeout=1)

    _assert_plain_event(result)
    assert result.payload == {"foo": 1}


def test_raw_dict_without_envelope_reads_back_as_event_with_matching_payload_model():
    source = _make_source(payload_model=Foo)
    source._queue.enqueue("events", {"foo": 1})

    result = source.get(timeout=1)

    _assert_plain_event(result)
    assert isinstance(result.payload, Foo)
    assert result.payload.foo == 1


@pytest.mark.anyio
async def test_raw_dict_without_envelope_reads_back_as_event_async():
    source = _make_source()
    assert source._async_queue is not None
    await source._async_queue.enqueue("events", {"foo": 1})

    result = await source.get_async(timeout=1)

    _assert_plain_event(result)
    assert result.payload == {"foo": 1}


# --- AC5 via the queue source: timeout=0 on an empty queue does not block -------------------------------------------


def test_queue_source_get_with_zero_timeout_on_empty_queue_raises_empty_without_blpop():
    import queue

    source = _make_source()
    store = source._queue._client
    calls: list[Any] = []
    original_blpop = store.blpop

    def tracking_blpop(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        return original_blpop(*args, **kwargs)

    store.blpop = tracking_blpop  # type: ignore[method-assign]

    with pytest.raises(queue.Empty):
        source.get(timeout=0)
    assert calls == []


# --- AC4 edge cases: envelope-adjacent and malformed dicts are raw payloads -----------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param({"is_terminated": False}, id="missing-payload-false"),
        pytest.param({"is_terminated": True}, id="missing-payload-true"),
    ],
)
def test_raw_dict_with_is_terminated_but_no_payload_key_is_raw_payload(raw: dict[str, Any]):
    source = _make_source()
    source._queue.enqueue("events", raw)

    result = source.get(timeout=1)

    _assert_plain_event(result)
    assert result.payload == raw


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param({"payload": "x", "is_terminated": "yes"}, id="str-yes"),
        pytest.param({"payload": "x", "is_terminated": "false"}, id="str-false"),
        pytest.param({"payload": "x", "is_terminated": 1}, id="int-1"),
        pytest.param({"payload": "x", "is_terminated": 0}, id="int-0"),
        pytest.param({"payload": "x", "is_terminated": None}, id="none"),
    ],
)
def test_raw_dict_with_non_bool_is_terminated_is_raw_payload(raw: dict[str, Any]):
    source = _make_source()
    source._queue.enqueue("events", raw)

    result = source.get(timeout=1)

    _assert_plain_event(result)
    assert result.payload == raw


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param({"payload": {"foo": 1}, "is_terminated": True}, id="stop-bad-payload"),
        pytest.param({"payload": "bad", "is_terminated": True, "job_id": 7}, id="job-complete-bad-payload"),
        pytest.param({"payload": None, "is_terminated": True, "job_id": "abc"}, id="job-id-str"),
        pytest.param({"payload": None, "is_terminated": True, "job_id": "7"}, id="job-id-numeric-str-strict"),
        pytest.param({"payload": None, "is_terminated": True, "job_id": True}, id="job-id-bool-strict"),
    ],
)
def test_malformed_control_event_does_not_raise_and_is_raw_payload(raw: dict[str, Any]):
    source = _make_source()
    source._queue.enqueue("events", raw)

    result = source.get(timeout=1)

    _assert_plain_event(result)
    assert result.payload == raw


@pytest.mark.anyio
async def test_malformed_control_event_does_not_raise_async():
    raw = {"payload": None, "is_terminated": True, "job_id": "abc"}
    source = _make_source()
    assert source._async_queue is not None
    await source._async_queue.enqueue("events", raw)

    result = await source.get_async(timeout=1)

    _assert_plain_event(result)
    assert result.payload == raw


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param({"payload": "STOP", "is_terminated": True, "extra": 1}, id="stop-with-extra-key"),
        pytest.param({"payload": "x", "is_terminated": False, "job_id": 1}, id="event-with-job-id"),
    ],
)
def test_envelope_like_dict_with_extra_keys_is_raw_payload(raw: dict[str, Any]):
    source = _make_source()
    source._queue.enqueue("events", raw)

    result = source.get(timeout=1)

    _assert_plain_event(result)
    assert result.payload == raw


# --- AC1 edge case: job_id 0 ----------------------------------------------------------------------------------------


def test_job_complete_event_with_zero_job_id_round_trips():
    source = _make_source()
    source.put(JobCompleteEvent(job_id=0))

    result = source.get(timeout=1)

    assert isinstance(result, JobCompleteEvent)
    assert result.job_id == 0


# --- AC4 edge case: raw list goes through payload_model -------------------------------------------------------------


def test_raw_list_reads_back_as_event_with_list_of_models():
    source = _make_source(payload_model=Foo)
    source._queue.enqueue("events", [{"foo": 1}])

    result = source.get(timeout=1)

    _assert_plain_event(result)
    assert result.payload == [Foo(foo=1)]


# --- AC5 via the queue source (async) -------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_queue_source_get_async_with_zero_timeout_on_empty_queue_raises_empty_without_blpop():
    import queue
    from unittest.mock import AsyncMock

    source = _make_source()
    assert source._async_queue is not None
    fake = source._async_queue._client
    tracking_blpop = AsyncMock(wraps=fake.blpop)
    fake.blpop = tracking_blpop  # type: ignore[method-assign]

    with pytest.raises(queue.Empty):
        await source.get_async(timeout=0)
    tracking_blpop.assert_not_awaited()
