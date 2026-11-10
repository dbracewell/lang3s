"""Retry decorators for synchronous and asynchronous functions.

Provides configurable retry mechanisms with exponential backoff and support
for excluding specific non-retryable exception types. Supports both bare
decorator usage (`@retry`) and parameterized invocation (`@retry(max_retries=5)`).
"""

import asyncio
import functools
import inspect
import time
from collections.abc import Awaitable, Callable
from typing import Any, ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")


def _options(
    first: Any,
    max_retries: int,
    delay_base: float,
) -> tuple[Callable[..., Any] | None, tuple[type[Exception], ...]]:
    """Parse and validate decorator parameters for bare vs parameterized usage.

    Handles polymorphic invocations:
    - Bare decorator: `@retry` passes the decorated function as `first`.
    - Parameterized: `@retry(...)` passes `no_retry` (or None) as `first`.

    Args:
        first: Either the decorated function, an Exception type, a sequence of
            Exception types, or None.
        max_retries: Maximum number of retry attempts after the initial failure.
        delay_base: Base multiplier for exponential backoff calculation (`delay_base ** attempt`).

    Returns:
        A tuple of `(callable_or_none, tuple_of_excluded_exceptions)`.

    Raises:
        ValueError: If `max_retries` or `delay_base` is negative.
        TypeError: If `first` is an invalid type for `no_retry`.
    """
    if max_retries < 0:
        raise ValueError("max_retries must be >= 0")
    if delay_base < 0:
        raise ValueError("delay_base must be >= 0")

    # If first is None, decorator called with no arguments like @retry()
    if first is None:
        return None, ()

    # If first is an Exception class, user passed @retry(no_retry=SomeException)
    if isinstance(first, type) and issubclass(first, Exception):
        return None, (first,)

    # If first is a list/tuple of Exceptions
    if isinstance(first, (list, tuple)):
        if not all(isinstance(item, type) and issubclass(item, Exception) for item in first):
            raise TypeError("Elements of no_retry must be Exception classes")
        return None, tuple(first)

    # If first is a callable and not a class, it's bare decorator usage: @retry def func(): ...
    if callable(first) and not isinstance(first, type):
        return first, ()

    raise TypeError("no_retry must be an Exception class or a sequence of Exception classes")


def retry(
    no_retry: type[Exception] | tuple[type[Exception], ...] | list[type[Exception]] | Callable[P, R] | None = None,
    max_retries: int = 3,
    delay_base: float = 2,
) -> Any:
    """Retry a synchronous function with exponential backoff upon encountering exceptions.

    Exponential delay is computed as `delay_base ** (attempt + 1)` seconds before each retry.

    Args:
        no_retry: Exception class or sequence of Exception classes that should not be
            retried (re-raised immediately). If used bare (`@retry`), this argument receives
            the wrapped function.
        max_retries: Maximum number of retries after an initial failure. Default is 3.
        delay_base: Base for exponential backoff delay calculation. Default is 2.

    Returns:
        Decorated synchronous function or a decorator closure.

    Raises:
        TypeError: If applied to an async coroutine function.
    """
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
                    # Do not retry if the exception matches excluded types or max retries exhausted
                    if isinstance(exc, excluded) or attempt == max_retries:
                        raise
                    # Exponential backoff sleep: delay_base ** (attempt + 1)
                    time.sleep(delay_base ** (attempt + 1))
            raise RuntimeError("Retry loop terminated unexpectedly")

        return wrapper

    return decorator(func) if func is not None else decorator


def retry_async(
    no_retry: (
        type[Exception]
        | tuple[type[Exception], ...]
        | list[type[Exception]]
        | Callable[P, Awaitable[R]]
        | None
    ) = None,
    max_retries: int = 3,
    delay_base: float = 2,
) -> Any:
    """Retry an asynchronous coroutine function with exponential backoff upon exception.

    Exponential delay is computed as `delay_base ** (attempt + 1)` seconds using `asyncio.sleep`.

    Args:
        no_retry: Exception class or sequence of Exception classes that should not be
            retried. If used bare (`@retry_async`), this argument receives the wrapped coroutine.
        max_retries: Maximum number of retries after an initial failure. Default is 3.
        delay_base: Base for exponential backoff delay calculation. Default is 2.

    Returns:
        Decorated asynchronous coroutine function or a decorator closure.

    Raises:
        TypeError: If applied to a synchronous function instead of a coroutine.
    """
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
                    # Do not retry if the exception matches excluded types or max retries exhausted
                    if isinstance(exc, excluded) or attempt == max_retries:
                        raise
                    # Non-blocking async sleep with exponential backoff
                    await asyncio.sleep(delay_base ** (attempt + 1))
            raise RuntimeError("Retry loop terminated unexpectedly")

        return wrapper

    return decorator(func) if func is not None else decorator
