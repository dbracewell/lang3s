import asyncio
import functools
import inspect
import time
from collections.abc import Awaitable, Callable
from typing import ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")


def _options(first, max_retries, delay_base):
    if max_retries < 0:
        raise ValueError("max_retries must be >= 0")
    if delay_base < 0:
        raise ValueError("delay_base must be >= 0")
    if first is None:
        return None, ()
    if isinstance(first, type) and issubclass(first, Exception):
        return None, (first,)
    if isinstance(first, (list, tuple)):
        if not all(isinstance(item, type) and issubclass(item, Exception) for item in first):
            raise TypeError("Elements of no_retry must be Exception classes")
        return None, tuple(first)
    if callable(first) and not isinstance(first, type):
        return first, ()
    raise TypeError("no_retry must be an Exception class or a sequence of Exception classes")


def retry(no_retry=None, max_retries=3, delay_base=2):
    """Retry a synchronous function, with optional exception exclusions and exponential delay."""
    func, excluded = _options(no_retry, max_retries, delay_base)

    def decorator(fn: Callable[P, R]) -> Callable[P, R]:
        if inspect.iscoroutinefunction(fn):
            raise TypeError("Cannot decorate a coroutine function with @retry; use @retry_async")

        @functools.wraps(fn)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            for attempt in range(max_retries + 1):
                try:
                    return fn(*args, **kwargs)
                except Exception as exc:
                    if isinstance(exc, excluded) or attempt == max_retries:
                        raise
                    time.sleep(delay_base ** (attempt + 1))
            raise RuntimeError("Retry loop terminated unexpectedly")

        return wrapper

    return decorator(func) if func is not None else decorator


def retry_async(no_retry=None, max_retries=3, delay_base=2):
    """Retry an asynchronous function, with optional exception exclusions and exponential delay."""
    func, excluded = _options(no_retry, max_retries, delay_base)

    def decorator(fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        if not inspect.iscoroutinefunction(fn):
            raise TypeError("@retry_async requires a coroutine function")

        @functools.wraps(fn)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            for attempt in range(max_retries + 1):
                try:
                    return await fn(*args, **kwargs)
                except Exception as exc:
                    if isinstance(exc, excluded) or attempt == max_retries:
                        raise
                    await asyncio.sleep(delay_base ** (attempt + 1))
            raise RuntimeError("Retry loop terminated unexpectedly")

        return wrapper

    return decorator(func) if func is not None else decorator
