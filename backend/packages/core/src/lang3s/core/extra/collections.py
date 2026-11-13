"""Collection algorithms and selection utilities.

Provides custom collection utilities including binary search with custom
comparison functions, and deterministic hash-based selection over items.
"""

from typing import Callable


def binary_search[T](
    data: list[T],
    match_func: Callable[[T], int],
) -> int:
    """Perform a binary search on a sorted list of data using a 3-way comparator.

    The list must be sorted in accordance with the ordering expected by `match_func`.

    Args:
        data: A sorted list of items to search through.
        match_func: A comparator function that accepts an item and returns:
            - `0`: Item matches the target.
            - `-1`: Target is smaller than the item (search left half).
            - `1`: Target is larger than the item (search right half).

    Returns:
        The zero-based index of the matching item in `data`, or `-1` if not found.
    """
    low = 0
    high = len(data) - 1

    while low <= high:
        # Calculate mid index avoiding overflow
        mid = (low + high) // 2
        current_item = data[mid]

        result = match_func(current_item)

        if result == 0:
            return mid  # Found target item
        elif result < 0:
            # Target is smaller; narrow search space to the left sub-array
            high = mid - 1
        else:
            # Target is larger; narrow search space to the right sub-array
            low = mid + 1

    return -1  # Target not found in the list


def hashed_select[T](
    name: str,
    items: list[T],
) -> T:
    """Deterministically select an item from a list based on the 32-bit hash of a string.

    Uses a 32-bit polynomial rolling hash (`hash * 31 + ord(char)`) with signed 32-bit
    overflow wrapping, ensuring stable and deterministic mapping (e.g. consistently
    assigning the same color to an entity type or category name across runs).

    Args:
        name: A string key used to compute the hash.
        items: A non-empty list of items to select from.

    Returns:
        The deterministically selected item from `items`.

    Raises:
        ZeroDivisionError: If `items` is empty.
    """
    hash_val = 0

    # Polynomial rolling hash: (hash_val * 31) + char_code
    for char in name:
        hash_val = (hash_val << 5) - hash_val + ord(char)
        # Keep within 32-bit unsigned integer boundary
        hash_val = hash_val & 0xFFFFFFFF
        # Convert to signed 32-bit integer representation
        if hash_val >= 0x80000000:
            hash_val -= 0x100000000

    # Pick index modulo length of the collection
    index = abs(hash_val) % len(items)
    return items[index]
