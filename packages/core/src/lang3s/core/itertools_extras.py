from collections.abc import Iterable


def filter_none[T](iterable: Iterable[T | None]) -> list[T]:
    return [item for item in iterable if item is not None]
