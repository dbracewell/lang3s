from typing import Callable


def binary_search[T](
    data: list[T],
    match_func: Callable[[T], int],
) -> int:
    """
    Perform a binary search on a sorted list of data.

    Args:
        data: A sorted list of items to search through.
        match_func: A function that takes an item and returns:
                    0 if it matches the target,
                    -1 if the target is smaller,
                    1 if the target is larger.

    Returns:
        The index of the found item, or -1 if not found.
    """
    low = 0
    high = len(data) - 1

    while low <= high:
        mid = (low + high) // 2
        current_item = data[mid]

        # match_func should return:
        #  0 if match
        # -1 if target is smaller than current (look left)
        #  1 if target is larger than current (look right)
        result = match_func(current_item)

        if result == 0:
            return mid  # Found it!
        elif result < 0:
            high = mid - 1
        else:
            low = mid + 1

    return -1  # Not found


def hashed_select[T](
    name: str,
    items: list[T],
) -> T:
    """
    Select an item from a list based on a hash of the given name.

    Args:
        name: A string used to compute the hash.
        items: A list of items to select from.

    Return:
        An item from the list, selected based on the hash of the name.
    """
    hash_val = 0

    for char in name:
        hash_val = (hash_val << 5) - hash_val + ord(char)
        hash_val = hash_val & 0xFFFFFFFF
        if hash_val >= 0x80000000:
            hash_val -= 0x100000000

    index = abs(hash_val) % len(items)
    return items[index]
