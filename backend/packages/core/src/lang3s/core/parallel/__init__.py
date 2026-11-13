"""Parallel execution frameworks, queues, and task runners for Lang3s.

Provides unified abstractions for concurrent task processing:
- `ThreadingManager`: Thread-based parallel task execution with barrier synchronization.
- `MultiprocessingManager`: Process-based parallel worker management across spawn/fork contexts.
- `AsyncManager`: Asyncio event-loop task orchestration and worker thread pooling.
- `QueueSource`, `RedisQueueSource`: In-memory and distributed message queues.
- `threaded_task_runner`, `multiprocessing_task_runner`, `async_task_runner`: Simple batch task executors.
- `Event`, `StopEvent`, `JobCompleteEvent`: Flow control and signaling markers for worker pipelines.
"""

from .asyncm import AsyncManager
from .core import Event, QueueSource, RedisQueueSource
from .process import MultiprocessingManager
from .task_runner import (
    AsyncTaskRunner,
    TaskRunner,
    async_task_runner,
    multiprocessing_task_runner,
    threaded_task_runner,
)
from .thread import ThreadingManager

__all__ = [
    "ThreadingManager",
    "MultiprocessingManager",
    "AsyncManager",
    "QueueSource",
    "RedisQueueSource",
    "Event",
    "TaskRunner",
    "AsyncTaskRunner",
    "async_task_runner",
    "threaded_task_runner",
    "multiprocessing_task_runner",
]
