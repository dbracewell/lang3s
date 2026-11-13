"""Iterator and generator utilities for stream processing and batching.

Provides memory-efficient generators for filtering `None` values while preserving
falsy values, and partitioning iterables into fixed-size batches.
"""

from collections.abc import Generator, Iterable


def filter_none[T](iterable: Iterable[T | None]) -> Generator[T, None, None]:
    """Filter out `None` values from an iterable, preserving other falsy values.

    Unlike `filter(bool, iterable)`, this generator strictly filters out `None`,
    retaining `0`, `False`, `""`, `[]`, etc.

    Args:
        iterable: An iterable sequence containing elements and possible `None` values.

    Yields:
        Non-None items in their original order.
    """
    for item in iterable:
        if item is not None:
            yield item


def batch_iterable[T](
    iterable: Iterable[T],
    batch_size: int,
) -> Generator[list[T], None, None]:
    """Split an iterable into consecutive chunks/batches of at most `batch_size`.

    Consumes elements lazily from the source iterable. The final batch may contain
    fewer than `batch_size` items if the total element count is not evenly divisible.

    Args:
        iterable: The input iterable to partition.
        batch_size: The maximum number of elements per batch; must be strictly positive.

    Yields:
        Lists of elements of length up to `batch_size`.

    Raises:
        ValueError: If `batch_size` is less than or equal to 0.
    """
    if batch_size <= 0:
        raise ValueError("batch_size must be greater than 0")

    batch: list[T] = []
    for item in iterable:
        batch.append(item)
        if len(batch) == batch_size:
            yield batch
            batch = []
    # Yield remaining elements in the final chunk if non-empty
    if batch:
        yield batch
