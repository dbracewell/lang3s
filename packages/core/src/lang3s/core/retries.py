import asyncio
import functools
import time
from collections.abc import Awaitable
from typing import Callable, ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")


def retry(
    no_retry: list[type[Exception]] | None = None,
    max_retries=3,
    delay_base=2,
):
    if no_retry is None:
        no_retry = []

    def decorator(func: Callable[P, R]) -> Callable[P, R]:

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    for exception in no_retry:
                        if isinstance(e, exception):
                            raise e
                    if attempt == max_retries:
                        raise e
                    time.sleep(delay_base ** (attempt + 1))

            raise Exception("Invalid Code Path")

        return wrapper

    return decorator


def retry_async(
    no_retry: list[type[Exception]] | None = None,
    max_retries=3,
    delay_base=2,
):
    if no_retry is None:
        no_retry = []

    def decorator(func: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            for attempt in range(max_retries + 1):
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    for exception in no_retry:
                        if isinstance(e, exception):
                            raise e
                    if attempt == max_retries:
                        raise e
                    await asyncio.sleep(delay_base ** (attempt + 1))

            raise Exception("Invalid Code Path")

        return wrapper

    return decorator
