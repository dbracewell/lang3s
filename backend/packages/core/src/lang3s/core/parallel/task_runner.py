"""Batch task execution utilities for threads, processes, and asyncio.

Provides protocols and implementations for executing batches of callable task triples
`(func, args, kwargs)` sequentially or concurrently using `ThreadPoolExecutor`,
`ProcessPoolExecutor`, or `asyncio`, preserving input ordering in yielded results.
"""

import inspect
import sys
from collections.abc import AsyncGenerator, Awaitable, Generator
from typing import Any, Callable, Iterable, Protocol


class TaskRunner(Protocol):
    """Protocol for runners that execute task triples `(func, args, kwargs)` and yield results.

    Yields return values in the exact order that tasks were supplied.
    """

    def __call__[T](
        self,
        function: Callable[..., T],
        args: Iterable[tuple[Any, ...]],
        *,
        max_workers: int = 1,
        initializer: Callable[..., Any] | None = None,
        initargs: tuple[Any, ...] = (),
    ) -> Generator[T, None, None]:
        """Execute the task triples and yield their results.

        Args:
            function: Callable to execute for each task.
            args: Iterable of tuples containing positional arguments for each task.
            max_workers: Maximum number of concurrent worker threads or processes.

        Yields:
            Return values of each task in original input sequence.
        """
        ...


class AsyncTaskRunner(Protocol):
    """Protocol for runners that execute async task triples `(func, args, kwargs)` and yield results.

    Yields return values in the exact order that tasks were supplied.
    """

    def __call__[T](
        self,
        function: Callable[..., T],
        args: Iterable[tuple[Any, ...]],
        *,
        max_workers: int = 1,
    ) -> AsyncGenerator[T, None]:
        """Execute the task triples asynchronously and yield their results.

        Args:
            function: Callable to execute for each task.
            args: Iterable of tuples containing positional arguments for each task.
            max_workers: Maximum number of concurrent asyncio tasks.

        Yields:
            Return values of each task in original input sequence.
        """
        ...


async def async_task_runner[T](
    function: Callable[..., T],
    args: Iterable[tuple[Any, ...]],
    *,
    max_workers: int = 1,
) -> AsyncGenerator[T, None]:
    """Execute a list of task triples concurrently using asyncio (or sequentially if max_workers=1).

    Maintains result order matching the input `tasks` list. Uses an `asyncio.Semaphore`
    to bound concurrency when `max_workers > 1`. Supports both coroutine functions
    (awaitables) and synchronous callables.

    Args:
        function: Callable to execute for each task.
        args: Iterable of tuples containing positional arguments for each task.
        max_workers: Maximum number of concurrent tasks. When set to 1, executes sequentially.

    Yields:
        Results of each task in the exact order specified in `tasks`.

    Raises:
        ValueError: If `max_workers` is less than or equal to 0.
    """
    if max_workers <= 0:
        raise ValueError("max_workers must be greater than 0")

    # Fast path: execute sequentially without semaphore/task overhead
    if max_workers == 1:
        for task_args in args:
            result = function(*task_args)
            if inspect.isawaitable(result):
                yield await result
            else:
                yield result
    else:
        import asyncio

        semaphore = asyncio.Semaphore(max_workers)

        async def _run_task(
            task: Callable[..., Awaitable[T] | T],
            args: tuple[Any, ...],
        ) -> T:
            async with semaphore:
                result = task(*args)
                if inspect.isawaitable(result):
                    return await result
                return result

        futures: list[asyncio.Task[T]] = []
        try:
            # Submit all tasks while retaining their submission order
            for task_args in args:
                futures.append(asyncio.create_task(_run_task(function, task_args)))
            # Iterate and yield results in input order
            for future in futures:
                yield await future
        finally:
            for future in futures:
                if not future.done():
                    future.cancel()
            if futures:
                await asyncio.gather(*futures, return_exceptions=True)
            futures.clear()


def threaded_task_runner[T](
    function: Callable[..., T],
    args: Iterable[tuple[Any, ...]],
    *,
    max_workers: int = 1,
    initializer: Callable[..., Any] | None = None,
    initargs: tuple[Any, ...] = (),
) -> Generator[T, None, None]:
    """Execute a list of task triples in a thread pool (or inline if max_workers=1).

    Maintains result order matching the input `tasks` list. Threading is ideal for
    I/O-bound operations (network requests, disk reads) where the GIL is released.

    Args:
        function: Callable to execute for each task.
        args: Iterable of tuples containing positional arguments for each task.
        max_workers: Number of worker threads. When set to 1, executes synchronously inline.

    Yields:
        Results of each task in the exact order specified in `tasks`.

    Raises:
        ValueError: If `max_workers` is less than or equal to 0.
    """
    if max_workers <= 0:
        raise ValueError("max_workers must be greater than 0")

    # Fast path: execute sequentially without thread pool overhead
    if max_workers == 1:
        if initializer:
            initializer(*initargs)
        for task_args in args:
            yield function(*task_args)
    else:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(
            max_workers=max_workers,
            initializer=initializer,
            initargs=initargs,
        ) as executor:
            futures = []
            try:
                # Submit all tasks while retaining their submission order
                for task_args in args:
                    futures.append(executor.submit(function, *task_args))
                # Iterate and yield results in input order
                for future in futures:
                    yield future.result()
            finally:
                executor.shutdown(wait=True, cancel_futures=True)
                futures.clear()


def multiprocessing_task_runner[T](
    function: Callable[..., T],
    args: Iterable[tuple[Any, ...]],
    *,
    max_workers: int = 1,
    initializer: Callable[..., Any] | None = None,
    initargs: tuple[Any, ...] = (),
) -> Generator[T, None, None]:
    """Execute a list of task triples in a process pool (or inline if max_workers=1).

    Maintains result order matching the input `tasks` list. Multiprocessing is ideal
    for CPU-bound computation (heavy numerical operations, tokenization, model scoring)
    to bypass Python's Global Interpreter Lock (GIL). Uses the `spawn` context on macOS
    and `fork` on Linux.

    Args:
        function: Callable to execute for each task.
        args: Iterable of tuples containing positional arguments for each task.
        max_workers: Number of worker processes. When set to 1, executes synchronously inline.
        initializer: A callable to be called before each worker process starts.
        initargs: A tuple of arguments to be passed to the initializer.

    Yields:
        Results of each task in the exact order specified in `tasks`.

    Raises:
        ValueError: If `max_workers` is less than or equal to 0.
    """
    if max_workers <= 0:
        raise ValueError("max_workers must be greater than 0")

    # Fast path: execute sequentially without process pool overhead
    if max_workers == 1:
        if initializer:
            initializer(*initargs)
        for task_args in args:
            yield function(*task_args)
    else:
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor

        # Select safe multiprocessing context ('spawn' on macOS avoids fork-related deadlocks)
        mp_context = multiprocessing.get_context("spawn" if sys.platform == "darwin" else "fork")
        with ProcessPoolExecutor(
            max_workers=max_workers,
            mp_context=mp_context,
            initializer=initializer,
            initargs=initargs,
        ) as executor:
            futures = []
            try:
                # Submit all tasks while retaining their submission order
                for task_args in args:
                    futures.append(executor.submit(function, *task_args))
                # Iterate and yield results in input order
                for future in futures:
                    yield future.result()
            finally:
                executor.shutdown(wait=True, cancel_futures=True)
                futures.clear()
