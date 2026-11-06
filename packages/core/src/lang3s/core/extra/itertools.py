from collections.abc import Generator, Iterable


def filter_none[T](iterable: Iterable[T | None]) -> Generator[T, None, None]:
    """
    Filter out None values from an iterable.

    Args:
        iterable: An iterable of items, which may include None values.

    Yields:
        Items from the iterable, excluding None values.

    """
    for item in iterable:
        if item is not None:
            yield item


def batch_iterable[T](
    iterable: Iterable[T],
    batch_size: int,
) -> Generator[list[T], None, None]:
    """
    Split an iterable into batches of a specified size.

    Args:
        iterable: An iterable of items to be batched.
        batch_size: The maximum size of each batch.

    Yields:
        Batches of items, where each batch is a list of items.

    """
    if batch_size <= 0:
        raise ValueError("batch_size must be greater than 0")

    batch: list[T] = []
    for item in iterable:
        batch.append(item)
        if len(batch) == batch_size:
            yield batch
            batch = []
    if batch:
        yield batch
