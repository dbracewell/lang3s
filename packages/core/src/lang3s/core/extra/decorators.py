import functools
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import ParamSpec, TypeVar

import psutil

from lang3s.core import get_logger


def trace_mem(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        logger = get_logger("ROOT")
        process = psutil.Process(os.getpid())
        mem_before = process.memory_info().rss / (1024**2)  # Convert to MB
        logger.info(f"Entering {func.__name__} | Current: {mem_before:.2f} MB")

        result = func(*args, **kwargs)

        mem_after = process.memory_info().rss / (1024**2)
        logger.info(f"Exiting {func.__name__} | Delta: {mem_after - mem_before:+.2f} MB | Total: {mem_after:.2f} MB")
        return result

    return wrapper


P = ParamSpec("P")
ReturnType = TypeVar("ReturnType")


@dataclass
class Result[R]:
    value: R | None = field(default=None)
    error: Exception | None = field(default=None)

    @property
    def is_ok(self) -> bool:
        return self.error is None


def sneaky_throws(
    logger: logging.Logger | None,
    formatter: Callable[..., str] | None = None,
) -> Callable[[Callable[P, ReturnType]], Callable[P, Result[ReturnType]]]:
    final_logger = logger if logger else get_logger("ROOT")

    def decorator(
        func: Callable[P, ReturnType],
    ) -> Callable[P, Result[ReturnType]]:
        @functools.wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> Result[ReturnType]:
            try:
                result = func(*args, **kwargs)
                return Result(value=result, error=None)
            except Exception as e:
                if formatter:
                    final_logger.error(formatter(e, *args, **kwargs), exc_info=True)
                else:
                    final_logger.error(e, exc_info=True)
                return Result(value=None, error=e)

        wrapper.__name__ = func.__name__
        wrapper.__doc__ = func.__doc__
        wrapper.__module__ = func.__module__  # type: ignore
        return wrapper

    return decorator
