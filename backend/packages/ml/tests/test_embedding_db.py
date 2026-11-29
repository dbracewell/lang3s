"""Story 042: ``EmbeddingDB.query`` finds the nearest item even when the index holds fewer items than ``max_neighbors``.

hnswlib's ``knn_query`` raises ``RuntimeError`` when asked for more neighbours than the index has live elements, and
``query`` used to swallow that and return ``[]``. The online clusterer then started a new cluster for nearly every item
until at least 10 clusters existed.

Embeddings are near-orthonormal directions, so the item an embedding was built from is unambiguously its nearest
neighbour (cosine similarity ~1.0) and every other item is near-orthogonal to it.
"""

import numpy as np
import pytest

from lang3s.ml.embedding_db import EmbeddingDB, LabeledItem

DIM = 32


def _directions(count: int, seed: int = 0) -> np.ndarray:
    """``count`` orthonormal row vectors in ``DIM`` dimensions."""
    rng = np.random.default_rng(seed)
    q, _ = np.linalg.qr(rng.normal(size=(DIM, count)))
    return q.T


def _db_with(count: int) -> tuple[EmbeddingDB[str], np.ndarray, list[int]]:
    db = EmbeddingDB[str](dimension=DIM)
    directions = _directions(count)
    labels = [db.add(f"item-{i}", directions[i]) for i in range(count)]
    return db, directions, labels


def _near(vector: np.ndarray, seed: int = 1) -> np.ndarray:
    """A slightly perturbed copy of ``vector``."""
    return vector + np.random.default_rng(seed).normal(scale=0.001, size=vector.shape)


# --------------------------------------------------------------------------------------------------------------------
# Fewer items than the default max_neighbors (10).
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("count", [1, 2, 5])
@pytest.mark.parametrize("exact", [True, False], ids=["identical", "close"])
def test_query_with_fewer_items_than_default_max_neighbors_returns_the_nearest(count: int, exact: bool) -> None:
    db, directions, labels = _db_with(count)
    target = count - 1
    embedding = directions[target] if exact else _near(directions[target])

    results = db.query(embedding)

    assert results, f"query returned no results with {count} item(s) in the index"
    top = results[0]
    assert top.label == labels[target]
    assert top.item == f"item-{target}"
    assert top.score == pytest.approx(1.0, abs=1e-3)


@pytest.mark.parametrize("count", [1, 2, 5])
def test_query_finds_each_item_with_fewer_items_than_default_max_neighbors(count: int) -> None:
    db, directions, labels = _db_with(count)

    for i in range(count):
        results = db.query(directions[i])
        assert results, f"query for item {i} returned no results with {count} item(s) in the index"
        assert results[0].label == labels[i]


@pytest.mark.parametrize(("count", "max_neighbors"), [(1, 2), (3, 4), (3, 50), (9, 10)])
def test_query_with_max_neighbors_larger_than_count_returns_the_nearest(count: int, max_neighbors: int) -> None:
    db, directions, labels = _db_with(count)

    results = db.query(directions[0], max_neighbors=max_neighbors)

    assert results
    assert results[0].label == labels[0]
    assert results[0].score == pytest.approx(1.0, abs=1e-3)


# --------------------------------------------------------------------------------------------------------------------
# Guards: behaviour that already works and must keep working.
# --------------------------------------------------------------------------------------------------------------------


def test_query_on_empty_db_returns_empty_list() -> None:
    db = EmbeddingDB[str](dimension=DIM)

    assert db.query(_directions(1)[0]) == []


def test_query_on_empty_db_with_explicit_max_neighbors_returns_empty_list() -> None:
    db = EmbeddingDB[str](dimension=DIM)

    assert db.query(_directions(1)[0], max_neighbors=1) == []


@pytest.mark.parametrize("count", [10, 11, 25])
def test_query_with_at_least_max_neighbors_items_returns_the_nearest_first(count: int) -> None:
    db, directions, labels = _db_with(count)
    target = count // 2

    results = db.query(_near(directions[target]))

    assert results
    assert results[0].label == labels[target]
    assert results[0].item == f"item-{target}"
    assert results[0].score == pytest.approx(1.0, abs=1e-3)


@pytest.mark.parametrize("count", [3, 12])
def test_query_with_max_neighbors_one_returns_the_nearest(count: int) -> None:
    db, directions, labels = _db_with(count)

    results = db.query(directions[1], max_neighbors=1)

    assert results
    assert results[0].label == labels[1]


# --------------------------------------------------------------------------------------------------------------------
# After remove (hnswlib mark_deleted) or rebuild, fewer than 10 live items remain.
# --------------------------------------------------------------------------------------------------------------------


def test_query_after_remove_leaves_fewer_than_max_neighbors_items_returns_the_nearest() -> None:
    db, directions, labels = _db_with(12)
    for label in labels[3:]:
        db.remove(label)
    # ``count`` is the next label to hand out, not the number of live items; only ``items`` shrinks on remove.
    assert db.count == 12
    assert len(db.items) == 3

    results = db.query(_near(directions[1]))

    assert results
    assert results[0].label == labels[1]
    assert results[0].item == "item-1"


def test_query_after_remove_never_returns_a_removed_item() -> None:
    db, directions, labels = _db_with(4)
    db.remove(labels[2])

    results = db.query(directions[2])

    assert all(result.label != labels[2] for result in results)


def test_query_after_rebuild_with_fewer_than_max_neighbors_items_returns_the_nearest() -> None:
    db, directions, labels = _db_with(12)
    keep = [labels[2], labels[7], labels[11]]
    db.rebuild([(LabeledItem(item=f"item-{label}", label=label), directions[label]) for label in keep])
    assert sorted(db.items) == keep

    results = db.query(_near(directions[7]))

    assert results
    assert results[0].label == 7
    assert results[0].item == "item-7"
    assert results[0].score == pytest.approx(1.0, abs=1e-3)


def test_query_after_rebuild_with_a_single_item_returns_it() -> None:
    db, directions, labels = _db_with(5)
    db.rebuild([(LabeledItem(item="item-4", label=labels[4]), directions[4])])

    results = db.query(directions[4])

    assert results
    assert results[0].label == labels[4]


# --------------------------------------------------------------------------------------------------------------------
# query returns up to max_neighbors results: min(k, live items), nearest first, never a removed item.
# --------------------------------------------------------------------------------------------------------------------


def _ranked_query(count: int) -> np.ndarray:
    """A query whose cosine similarity to item ``i`` strictly decreases with ``i``."""
    directions = _directions(count)
    weights = np.linspace(1.0, 0.1, count)
    return weights @ directions


@pytest.mark.parametrize(("count", "max_neighbors"), [(5, 3), (5, 5), (5, 10), (12, 10), (12, 4), (1, 3), (3, 1)])
def test_query_returns_min_of_max_neighbors_and_live_count(count: int, max_neighbors: int) -> None:
    db, _, labels = _db_with(count)

    results = db.query(_ranked_query(count), max_neighbors=max_neighbors)

    assert len(results) == min(max_neighbors, count)
    assert [result.label for result in results] == labels[: len(results)]
    assert len({result.label for result in results}) == len(results)


def test_query_default_max_neighbors_returns_ten_results_from_a_larger_db() -> None:
    db, _, labels = _db_with(25)

    results = db.query(_ranked_query(25))

    assert [result.label for result in results] == labels[:10]


@pytest.mark.parametrize("count", [2, 6, 15])
def test_query_scores_are_non_increasing_and_nearest_first(count: int) -> None:
    db, directions, labels = _db_with(count)
    target = count - 1

    results = db.query(_near(directions[target]), max_neighbors=count)

    assert len(results) == count
    assert results[0].label == labels[target]
    scores = [result.score for result in results]
    assert all(a >= b for a, b in zip(scores, scores[1:]))
    for result in results:
        assert result.item == f"item-{result.label}"


def test_query_with_many_neighbors_never_returns_removed_items() -> None:
    db, directions, labels = _db_with(12)
    removed = set(labels[::2])
    for label in removed:
        db.remove(label)

    results = db.query(_ranked_query(12), max_neighbors=12)

    assert len(results) == 12 - len(removed)
    assert {result.label for result in results} == set(labels) - removed


@pytest.mark.parametrize("max_neighbors", [0, -1, -10])
def test_query_with_non_positive_max_neighbors_returns_empty_list(max_neighbors: int) -> None:
    db, directions, _ = _db_with(5)

    assert db.query(directions[0], max_neighbors=max_neighbors) == []


@pytest.mark.parametrize("max_neighbors", [0, -1])
def test_query_on_empty_db_with_non_positive_max_neighbors_returns_empty_list(max_neighbors: int) -> None:
    db = EmbeddingDB[str](dimension=DIM)

    assert db.query(_directions(1)[0], max_neighbors=max_neighbors) == []
