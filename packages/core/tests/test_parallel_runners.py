import operator

import pytest

from lang3s.core.parallel.core import Event, JobCompleteEvent, StopEvent
from lang3s.core.parallel.task_runner import async_task_runner, multiprocessing_task_runner, threaded_task_runner
from lang3s.core.parallel.thread import BasicQueueSource


@pytest.mark.parametrize('runner', [threaded_task_runner, multiprocessing_task_runner])
@pytest.mark.parametrize('workers', [1, 2])
def test_runner_results_and_empty_input(runner, workers):
    tasks = [(operator.add, (1, 2), {}), (operator.mul, (3, 4), {})]
    assert list(runner(tasks, max_workers=workers)) == [3, 12]
    assert list(runner([], max_workers=workers)) == []


@pytest.mark.parametrize('runner', [threaded_task_runner, multiprocessing_task_runner])
def test_runner_rejects_invalid_worker_count_and_propagates_error(runner):
    with pytest.raises(ValueError, match='max_workers'):
        list(runner([], max_workers=0))
    with pytest.raises(ZeroDivisionError):
        list(runner([(operator.truediv, (1, 0), {})], max_workers=2))


@pytest.mark.anyio
@pytest.mark.parametrize('workers', [1, 2])
async def test_async_runner_results_and_empty_input(workers):
    async def async_add(a: int, b: int) -> int:
        return a + b

    async def async_mul(a: int, b: int) -> int:
        return a * b

    tasks = [(async_add, (1, 2), {}), (async_mul, (3, 4), {})]
    assert [res async for res in async_task_runner(tasks, max_workers=workers)] == [3, 12]
    assert [res async for res in async_task_runner([], max_workers=workers)] == []


@pytest.mark.anyio
async def test_async_runner_rejects_invalid_worker_count_and_propagates_error():
    async def async_div(a: int, b: int) -> float:
        return a / b

    with pytest.raises(ValueError, match='max_workers'):
        [res async for res in async_task_runner([], max_workers=0)]
    with pytest.raises(ZeroDivisionError):
        [res async for res in async_task_runner([(async_div, (1, 0), {})], max_workers=2)]


def test_queue_broadcast_and_control_events():
    queue = BasicQueueSource(workers=2, maxsize=0)
    queue.put(Event(payload='data'))
    queue.job_complete(7)
    queue.stop()
    assert queue.get(timeout=1).payload == 'data'
    assert [queue.get(timeout=1).job_id for _ in range(2)] == [7, 7]
    assert all(isinstance(queue.get(timeout=1), StopEvent) for _ in range(2))
    assert queue.empty()
    with pytest.raises(ValueError):
        JobCompleteEvent(job_id=7, is_terminated=False)


@pytest.mark.anyio
async def test_async_queue_roundtrip():
    import asyncio

    from lang3s.core.parallel.asyncm import AsyncQueueSource

    queue = AsyncQueueSource(workers=1, maxsize=1)
    await queue.put_async(Event(payload='hello'))
    received = await asyncio.wait_for(queue.get_async(), timeout=1)
    assert received.payload == 'hello'
    assert queue.empty()


def double_event(event):
    return Event(payload=event.payload * 2)


@pytest.mark.parametrize('manager_type', ['thread', 'process'])
def test_worker_manager_maps_queued_events_and_stops(manager_type):
    from lang3s.core.parallel.process import MultiprocessingManager
    from lang3s.core.parallel.thread import ThreadingManager

    manager = ThreadingManager(workers=1) if manager_type == 'thread' else MultiprocessingManager(workers=1)
    try:
        queue = manager.create_queue()
        queue.put(Event(payload=2))
        queue.put(Event(payload=4))
        queue.stop()
        assert [item.payload for item in manager.imap(double_event, queue)] == [4, 8]
    finally:
        manager.shutdown()
