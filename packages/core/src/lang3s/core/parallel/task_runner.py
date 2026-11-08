import sys
from collections.abc import Generator
from typing import Callable, Protocol


class TaskRunner(Protocol):
    """Protocol for runners yielding results of callable, args, and kwargs triples."""
    def __call__[T](
        self,
        tasks: list[tuple[Callable[..., T], tuple, dict]],
        *,
        max_workers: int = 1,
    ) -> Generator[T, None, None]: ...


def threaded_task_runner[T](
    tasks: list[tuple[Callable[..., T], tuple, dict]],
    *,
    max_workers: int = 1,
) -> Generator[T, None, None]:
    """Run task triples sequentially or in a thread pool, yielding results in input order."""
    if max_workers <= 0:
        raise ValueError("max_workers must be greater than 0")

    if max_workers == 1:
        for task, args, kwargs in tasks:
            yield task(*args, **kwargs)
    else:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = []
            try:
                for task, args, kwargs in tasks:
                    futures.append(executor.submit(task, *args, **kwargs))
                for future in futures:
                    yield future.result()
            finally:
                futures.clear()


def multiprocessing_task_runner[T](
    tasks: list[tuple[Callable[..., T], tuple, dict]],
    *,
    max_workers: int = 1,
) -> Generator[T, None, None]:
    """Run task triples sequentially or in a process pool, yielding results in input order."""
    if max_workers <= 0:
        raise ValueError("max_workers must be greater than 0")

    if max_workers == 1:
        for task, args, kwargs in tasks:
            yield task(*args, **kwargs)
    else:
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor

        mp_context = multiprocessing.get_context("spawn" if sys.platform == "darwin" else "fork")
        with ProcessPoolExecutor(
            max_workers=max_workers,
            mp_context=mp_context,
        ) as executor:
            futures = []
            try:
                for task, args, kwargs in tasks:
                    futures.append(executor.submit(task, *args, **kwargs))
                for future in futures:
                    yield future.result()
            finally:
                futures.clear()
