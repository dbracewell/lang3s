import pytest

from lang3s.core.extra.collections import binary_search, hashed_select
from lang3s.core.extra.itertools import batch_iterable, filter_none
from lang3s.core.normalizers import normalize_text, normalize_url


def test_filter_none_preserves_other_falsy_values():
    assert list(filter_none([None, 0, False, "", None, "a"])) == [0, False, "", "a"]


@pytest.mark.parametrize("size, expected", [(1, [[1], [2], [3]]), (2, [[1, 2], [3]]), (4, [[1, 2, 3]])])
def test_batch_iterable(size, expected):
    assert list(batch_iterable(iter([1, 2, 3]), size)) == expected
    assert list(batch_iterable([], size)) == []


@pytest.mark.parametrize("size", [0, -1])
def test_batch_iterable_rejects_nonpositive_size(size):
    with pytest.raises(ValueError):
        list(batch_iterable([1], size))


@pytest.mark.parametrize("target, expected", [(1, 0), (3, 1), (5, 2), (0, -1), (4, -1), (6, -1)])
def test_binary_search(target, expected):
    assert binary_search([1, 3, 5], lambda value: (target > value) - (target < value)) == expected
    assert binary_search([], lambda value: 0) == -1


def test_hashed_select_is_deterministic():
    items = ["a", "b", "c"]
    assert hashed_select("name", items) in items
    assert hashed_select("name", items) == hashed_select("name", items)
    with pytest.raises(ZeroDivisionError):
        hashed_select("name", [])


def test_normalize_text():
    assert normalize_text("  “Cafe\u0301”\u200b &amp;  Tea\n") == '"Café" & Tea'


def test_normalize_url():
    assert normalize_url("HTTP://Example.COM:80/a") == "http://example.com/a"
