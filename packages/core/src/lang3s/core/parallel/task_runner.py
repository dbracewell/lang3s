"""Batch task execution utilities for threads and processes.

Provides protocols and implementations for executing batches of callable task triples
`(func, args, kwargs)` sequentially or concurrently using `ThreadPoolExecutor`
or `ProcessPoolExecutor`, preserving input ordering in yielded results.
"""

import sys
from collections.abc import Generator
from typing import Any, Callable, Protocol


class TaskRunner(Protocol):
    """Protocol for runners that execute task triples `(func, args, kwargs)` and yield results.

    Yields return values in the exact order that tasks were supplied.
    """

    def __call__[T](
        self,
        tasks: list[tuple[Callable[..., T], tuple[Any, ...], dict[str, Any]]],
        *,
        max_workers: int = 1,
    ) -> Generator[T, None, None]:
        """Execute the task triples and yield their results.

        Args:
            tasks: List of `(callable, positional_args_tuple, keyword_args_dict)` triples.
            max_workers: Maximum number of concurrent worker threads or processes.

        Yields:
            Return values of each task in original input sequence.
        """
        ...


def threaded_task_runner[T](
    tasks: list[tuple[Callable[..., T], tuple[Any, ...], dict[str, Any]]],
    *,
    max_workers: int = 1,
) -> Generator[T, None, None]:
    """Execute a list of task triples in a thread pool (or inline if max_workers=1).

    Maintains result order matching the input `tasks` list. Threading is ideal for
    I/O-bound operations (network requests, disk reads) where the GIL is released.

    Args:
        tasks: List of `(callable, args_tuple, kwargs_dict)` tuples to execute.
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
        for task, args, kwargs in tasks:
            yield task(*args, **kwargs)
    else:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = []
            try:
                # Submit all tasks while retaining their submission order
                for task, args, kwargs in tasks:
                    futures.append(executor.submit(task, *args, **kwargs))
                # Iterate and yield results in input order
                for future in futures:
                    yield future.result()
            finally:
                futures.clear()


def multiprocessing_task_runner[T](
    tasks: list[tuple[Callable[..., T], tuple[Any, ...], dict[str, Any]]],
    *,
    max_workers: int = 1,
) -> Generator[T, None, None]:
    """Execute a list of task triples in a process pool (or inline if max_workers=1).

    Maintains result order matching the input `tasks` list. Multiprocessing is ideal
    for CPU-bound computation (heavy numerical operations, tokenization, model scoring)
    to bypass Python's Global Interpreter Lock (GIL). Uses the `spawn` context on macOS
    and `fork` on Linux.

    Args:
        tasks: List of `(callable, args_tuple, kwargs_dict)` tuples to execute.
        max_workers: Number of worker processes. When set to 1, executes synchronously inline.

    Yields:
        Results of each task in the exact order specified in `tasks`.

    Raises:
        ValueError: If `max_workers` is less than or equal to 0.
    """
    if max_workers <= 0:
        raise ValueError("max_workers must be greater than 0")

    # Fast path: execute sequentially without process pool overhead
    if max_workers == 1:
        for task, args, kwargs in tasks:
            yield task(*args, **kwargs)
    else:
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor

        # Select safe multiprocessing context ('spawn' on macOS avoids fork-related deadlocks)
        mp_context = multiprocessing.get_context("spawn" if sys.platform == "darwin" else "fork")
        with ProcessPoolExecutor(
            max_workers=max_workers,
            mp_context=mp_context,
        ) as executor:
            futures = []
            try:
                # Submit all tasks while retaining their submission order
                for task, args, kwargs in tasks:
                    futures.append(executor.submit(task, *args, **kwargs))
                # Iterate and yield results in input order
                for future in futures:
                    yield future.result()
            finally:
                futures.clear()
