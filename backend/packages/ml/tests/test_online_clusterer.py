"""Story 042: the online clusterer works with small batches and keeps clusters that are still growing.

The synthetic data is a handful of well-separated groups: each group is an orthonormal direction in a 128-d space plus
small Gaussian noise, so any two items of the same group are near-identical and items of different groups are
near-orthogonal. Item names are ``"<group>-<index>"``.
"""

import ast
import inspect
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from lang3s.ml.cluster.online import DefaultOnlineClusterer, ReducedCentroidCluster
from lang3s.ml.extra.math import cosine


def _online_path() -> Path:
    source = inspect.getsourcefile(DefaultOnlineClusterer)
    assert source is not None
    return Path(source).resolve()


ONLINE_PATH = _online_path()

DIM = 128
NOISE = 0.01
N_DIRECTIONS = 12


def _directions(seed: int = 0) -> np.ndarray:
    """``N_DIRECTIONS`` orthonormal row vectors in ``DIM`` dimensions."""
    rng = np.random.default_rng(seed)
    q, _ = np.linalg.qr(rng.normal(size=(DIM, N_DIRECTIONS)))
    return q.T


class _Data:
    """Builds items and embeddings group by group, in the order the caller asks for them."""

    def __init__(self, seed: int = 0) -> None:
        self.rng = np.random.default_rng(seed + 1)
        self.directions = _directions(seed)
        self.groups: dict[str, int] = {}
        self.counts: Counter[str] = Counter()
        self.items: list[str] = []
        self.embeddings: list[np.ndarray] = []
        self.by_item: dict[str, np.ndarray] = {}

    def add(self, group: str, count: int, direction: np.ndarray | None = None) -> None:
        """Add ``count`` noisy copies of ``direction`` (by default the group's own orthonormal direction)."""
        if group not in self.groups:
            self.groups[group] = len(self.groups)
        base = self.directions[self.groups[group]] if direction is None else direction
        for _ in range(count):
            name = f"{group}-{self.counts[group]}"
            self.counts[group] += 1
            embedding = base + self.rng.normal(scale=NOISE, size=DIM)
            self.items.append(name)
            self.embeddings.append(embedding)
            self.by_item[name] = embedding

    def items_of(self, group: str) -> set[str]:
        return {item for item in self.items if item.split("-")[0] == group}


def _round_robin(data: _Data, groups: list[str], total: int) -> None:
    """Add ``total`` items, cycling through ``groups`` one item at a time."""
    for i in range(total):
        data.add(groups[i % len(groups)], 1)


def _all_items(clusters) -> list[str]:
    return [item for cluster in clusters for item in cluster.items]


def _group_of(item: str) -> str:
    return item.split("-")[0]


# --------------------------------------------------------------------------------------------------------------------
# AC1: the reducer dimension is smaller than the batch size, and several batches don't raise "Reducer not fitted".
# --------------------------------------------------------------------------------------------------------------------

SMALL_BATCH_SIZES = [2, 3, 10, 50, 64]


@pytest.mark.parametrize("batch_size", SMALL_BATCH_SIZES)
def test_reducer_dimension_is_smaller_than_batch_size(batch_size: int) -> None:
    clusterer = DefaultOnlineClusterer[str](batch_size=batch_size)

    assert 1 <= clusterer.reduced_dimensions < batch_size
    assert clusterer.reduced_dimensions == min(64, batch_size - 1)


@pytest.mark.parametrize("batch_size", SMALL_BATCH_SIZES)
def test_reducer_pca_uses_the_chosen_dimension(batch_size: int) -> None:
    clusterer = DefaultOnlineClusterer[str](batch_size=batch_size)

    assert clusterer.reducer.pca.n_components == clusterer.reduced_dimensions
    assert clusterer.index.dim == clusterer.reduced_dimensions


def test_large_batch_size_keeps_requested_n_components() -> None:
    clusterer = DefaultOnlineClusterer[str](n_components=64, batch_size=100)

    assert clusterer.reduced_dimensions == 64
    assert clusterer.reducer.pca.n_components == 64
    assert clusterer.index.dim == 64


def test_small_n_components_is_kept_when_below_batch_size() -> None:
    clusterer = DefaultOnlineClusterer[str](n_components=16, batch_size=50)

    assert clusterer.reduced_dimensions == 16
    assert clusterer.reducer.pca.n_components == 16


def test_n_components_equal_to_batch_size_is_capped() -> None:
    clusterer = DefaultOnlineClusterer[str](n_components=50, batch_size=50)

    assert clusterer.reduced_dimensions == 49
    assert clusterer.reducer.pca.n_components == 49


@pytest.mark.parametrize("batch_size", [1, 0, -5])
def test_batch_size_below_two_raises_value_error(batch_size: int) -> None:
    with pytest.raises(ValueError):
        DefaultOnlineClusterer[str](batch_size=batch_size)


@pytest.mark.parametrize("batch_size", SMALL_BATCH_SIZES)
def test_fit_on_several_small_batches_does_not_raise(batch_size: int) -> None:
    data = _Data()
    _round_robin(data, ["A", "B", "C"], 4 * batch_size)
    clusterer = DefaultOnlineClusterer[str](batch_size=batch_size, min_cluster_size=1)

    clusters = clusterer.fit(data.items, data.embeddings)

    assert clusters
    assert sorted(_all_items(clusters)) == sorted(data.items)


def test_fit_with_a_trailing_partial_batch_does_not_raise() -> None:
    data = _Data()
    _round_robin(data, ["A", "B", "C"], 4 * 10 + 3)
    clusterer = DefaultOnlineClusterer[str](batch_size=10, min_cluster_size=1)

    clusters = clusterer.fit(data.items, data.embeddings)

    assert sorted(_all_items(clusters)) == sorted(data.items)


def test_partial_fit_one_item_at_a_time_then_finish() -> None:
    data = _Data()
    _round_robin(data, ["A", "B", "C"], 23)
    # Integer ids: a single ``str`` item is itself a Sequence, which partial_fit would treat as a batch.
    clusterer = DefaultOnlineClusterer[int](batch_size=5, min_cluster_size=1)

    for item_id, embedding in enumerate(data.embeddings):
        clusterer.partial_fit(item_id, embedding)
    clusters = clusterer.finish()

    assert clusters
    assert sorted(_all_items(clusters)) == list(range(len(data.items)))


# --------------------------------------------------------------------------------------------------------------------
# AC2: periodic merges keep clusters smaller than min_cluster_size; only finish() drops them.
# --------------------------------------------------------------------------------------------------------------------


def _growing_group_data(batch_size: int, big: int, small: int, batches: int) -> _Data:
    """Each batch has ``big`` items of A, B and C and ``small`` items of the slowly growing group D."""
    data = _Data()
    for _ in range(batches):
        for group in ("A", "B", "C"):
            data.add(group, big)
        data.add("D", small)
    assert len(data.items) == batch_size * batches
    return data


def _feed_batch(clusterer: DefaultOnlineClusterer[str], data: _Data, start: int, stop: int) -> None:
    clusterer.partial_fit(data.items[start:stop], data.embeddings[start:stop])


def test_periodic_merge_keeps_clusters_below_min_cluster_size() -> None:
    data = _growing_group_data(batch_size=100, big=32, small=4, batches=1)
    clusterer = DefaultOnlineClusterer[str](batch_size=100, merge_frequency=1, min_cluster_size=8)

    _feed_batch(clusterer, data, 0, 100)  # one full batch, which triggers a periodic merge

    in_index = _all_items(clusterer.index.get_items())
    assert data.items_of("D") <= set(in_index)
    assert sorted(in_index) == sorted(data.items)


# Two sub-groups X1 and X2 with cosine similarity 0.8 between their directions: below ``SPLIT_EPSILON`` (so batch
# processing keeps them apart) but above ``JOIN_EPSILON`` (so a merge joins them).
SPLIT_EPSILON = 0.95
JOIN_EPSILON = 0.65
PAIR_COSINE = 0.8


def _pair_directions(data: _Data) -> tuple[np.ndarray, np.ndarray]:
    """Unit directions for X1 and X2 with cosine ``PAIR_COSINE``.

    They use the last two directions, which no named group takes, so every other group is orthogonal to them.
    """
    x1 = data.directions[N_DIRECTIONS - 2]
    x2 = PAIR_COSINE * x1 + np.sqrt(1 - PAIR_COSINE**2) * data.directions[N_DIRECTIONS - 1]
    return x1, x2


def _pair_data(big: int, pair: int, small: int) -> _Data:
    """Groups A and B (``big`` items each), X1 and X2 (``pair`` items each), D and C (``small`` items each)."""
    data = _Data()
    data.add("A", big)
    data.add("B", big)
    x1, x2 = _pair_directions(data)
    data.add("X1", pair, direction=x1)
    data.add("X2", pair, direction=x2)
    data.add("D", small)
    data.add("C", small)
    return data


def _groups_per_cluster(clusters) -> list[str]:
    return sorted("".join(sorted({_group_of(item) for item in cluster.items})) for cluster in clusters)


def _cluster_of(clusters, group: str):
    matches = [cluster for cluster in clusters if any(_group_of(item) == group for item in cluster.items)]
    assert len(matches) == 1
    return matches[0]


def _pair_clusterer(batch_size: int, merge_frequency: int, min_cluster_size: int) -> DefaultOnlineClusterer[str]:
    return DefaultOnlineClusterer[str](
        batch_size=batch_size,
        epsilon=SPLIT_EPSILON,
        merge_epsilon=JOIN_EPSILON,
        merge_frequency=merge_frequency,
        min_cluster_size=min_cluster_size,
    )


def test_without_a_periodic_merge_the_pair_stays_in_two_clusters() -> None:
    # Control for the next test: batch processing alone must not join X1 and X2.
    data = _pair_data(big=32, pair=15, small=3)
    clusterer = _pair_clusterer(batch_size=100, merge_frequency=100, min_cluster_size=8)

    clusterer.partial_fit(data.items, data.embeddings)

    clusters = clusterer.index.get_items()
    assert _groups_per_cluster(clusters) == ["A", "B", "C", "D", "X1", "X2"]
    x1, x2 = _cluster_of(clusters, "X1"), _cluster_of(clusters, "X2")
    # The pair sits between the two thresholds in the full space (merge) and below epsilon in the reduced space.
    assert JOIN_EPSILON < cosine(x1.centroid, x2.centroid) < SPLIT_EPSILON
    assert cosine(x1.reduced_centroid, x2.reduced_centroid) < SPLIT_EPSILON


def test_periodic_merge_still_merges_similar_clusters() -> None:
    data = _pair_data(big=32, pair=15, small=3)
    clusterer = _pair_clusterer(batch_size=100, merge_frequency=1, min_cluster_size=8)

    clusterer.partial_fit(data.items, data.embeddings)  # one full batch, then a periodic merge

    clusters = clusterer.index.get_items()
    assert _groups_per_cluster(clusters) == ["A", "B", "C", "D", "X1X2"]
    assert set(_cluster_of(clusters, "X1").items) == data.items_of("X1") | data.items_of("X2")
    # D and C (3 items each, below min_cluster_size=8) are still kept after the periodic merge.
    assert set(_cluster_of(clusters, "D").items) == data.items_of("D")
    assert set(_cluster_of(clusters, "C").items) == data.items_of("C")
    assert sorted(_all_items(clusters)) == sorted(data.items)


def test_cluster_that_grows_past_min_cluster_size_survives_periodic_merges() -> None:
    data = _growing_group_data(batch_size=100, big=32, small=4, batches=2)
    clusterer = DefaultOnlineClusterer[str](batch_size=100, merge_frequency=1, min_cluster_size=8)

    clusters = clusterer.fit(data.items, data.embeddings)

    d_clusters = [cluster for cluster in clusters if any(_group_of(item) == "D" for item in cluster.items)]
    assert len(d_clusters) == 1
    assert set(d_clusters[0].items) == data.items_of("D")


def test_growing_cluster_survives_with_small_batches() -> None:
    # batch 1: 8 A + 2 B, batch 2: 7 A + 3 B. B has 2 items at the first periodic merge and 5 at finish.
    data = _Data()
    data.add("A", 8)
    data.add("B", 2)
    data.add("A", 7)
    data.add("B", 3)
    clusterer = DefaultOnlineClusterer[str](batch_size=10, merge_frequency=1, min_cluster_size=5)

    clusters = clusterer.fit(data.items, data.embeddings)

    final_items = set(_all_items(clusters))
    assert data.items_of("B") <= final_items
    assert final_items == set(data.items)


def test_finish_drops_clusters_still_below_min_cluster_size() -> None:
    data = _growing_group_data(batch_size=100, big=32, small=4, batches=1)
    clusterer = DefaultOnlineClusterer[str](batch_size=100, merge_frequency=1, min_cluster_size=8)

    _feed_batch(clusterer, data, 0, 100)
    clusters = clusterer.finish()

    final_items = set(_all_items(clusters))
    assert final_items.isdisjoint(data.items_of("D"))
    assert final_items == data.items_of("A") | data.items_of("B") | data.items_of("C")


# --------------------------------------------------------------------------------------------------------------------
# AC3: every item added before finish is in the final result exactly once, unless its cluster is too small at flush.
# --------------------------------------------------------------------------------------------------------------------


def _mixed_data(per_batch: list[tuple[str, int]], batches: int) -> _Data:
    data = _Data()
    for b in range(batches):
        for group, count in per_batch:
            data.add(group, count)
        # Tiny outlier groups: E gets one item in the first two batches, F a single item in the last batch.
        if b < 2:
            data.add("E", 1)
        if b == batches - 1:
            data.add("F", 1)
    return data


@pytest.mark.parametrize(
    ("batch_size", "per_batch"),
    [
        (100, [("A", 30), ("B", 30), ("C", 30), ("G", 2)]),
        (10, [("A", 3), ("B", 3), ("G", 2)]),
    ],
)
def test_items_are_kept_exactly_once_unless_their_cluster_is_too_small(
    batch_size: int, per_batch: list[tuple[str, int]]
) -> None:
    data = _mixed_data(per_batch, batches=4)
    clusterer = DefaultOnlineClusterer[str](batch_size=batch_size, merge_frequency=1, min_cluster_size=5)

    clusters = clusterer.fit(data.items, data.embeddings)

    final_items = _all_items(clusters)
    duplicates = [item for item, count in Counter(final_items).items() if count > 1]
    assert duplicates == []
    expected = set(data.items) - data.items_of("E") - data.items_of("F")
    assert set(final_items) == expected
    # G only ever has 2 items per batch, so it is below min_cluster_size at every periodic merge.
    assert data.items_of("G") <= set(final_items)


def test_items_are_kept_with_default_merge_frequency() -> None:
    # G gets one item per group round, so it has about 5 items at the periodic merge after the fifth full batch
    # (below min_cluster_size=6) and 7 items at finish.
    data = _mixed_data([("A", 30), ("B", 30), ("C", 30), ("G", 1)], batches=7)
    clusterer = DefaultOnlineClusterer[str](batch_size=100, min_cluster_size=6)

    clusters = clusterer.fit(data.items, data.embeddings)

    final_items = _all_items(clusters)
    assert len(final_items) == len(set(final_items))
    assert set(final_items) == set(data.items) - data.items_of("E") - data.items_of("F")


# --------------------------------------------------------------------------------------------------------------------
# AC4: add_item keeps the centroid as the plain mean of all item embeddings; merge gives the size-weighted mean.
# --------------------------------------------------------------------------------------------------------------------


def _cluster(items: list[str], centroid: list[float], reduced: list[float]) -> ReducedCentroidCluster[str]:
    return ReducedCentroidCluster(
        cluster_id=0,
        items=list(items),
        centroid=np.array(centroid, dtype=np.float64),
        reduced_centroid=np.array(reduced, dtype=np.float64),
    )


def test_add_item_centroid_is_mean_of_unit_vectors() -> None:
    cluster = _cluster(["a"], [1.0, 0.0, 0.0], [1.0, 0.0])

    cluster.add_item("b", np.array([0.0, 1.0, 0.0]), np.array([0.0, 1.0]))

    np.testing.assert_allclose(cluster.centroid, [0.5, 0.5, 0.0], atol=1e-12)
    np.testing.assert_allclose(cluster.reduced_centroid, [0.5, 0.5], atol=1e-12)
    assert cluster.items == ["a", "b"]

    cluster.add_item("c", np.array([0.0, 0.0, 1.0]), np.array([1.0, 1.0]))

    np.testing.assert_allclose(cluster.centroid, [1 / 3, 1 / 3, 1 / 3], atol=1e-12)
    np.testing.assert_allclose(cluster.reduced_centroid, [2 / 3, 2 / 3], atol=1e-12)
    assert cluster.items == ["a", "b", "c"]


def test_add_item_centroid_is_mean_of_non_unit_vectors() -> None:
    cluster = _cluster(["a"], [2.0, 0.0], [6.0, 0.0, 0.0])

    cluster.add_item("b", np.array([0.0, 4.0]), np.array([0.0, 0.0, 3.0]))

    np.testing.assert_allclose(cluster.centroid, [1.0, 2.0], atol=1e-12)
    np.testing.assert_allclose(cluster.reduced_centroid, [3.0, 0.0, 1.5], atol=1e-12)

    cluster.add_item("c", np.array([4.0, 2.0]), np.array([0.0, 9.0, 0.0]))

    np.testing.assert_allclose(cluster.centroid, [2.0, 2.0], atol=1e-12)
    np.testing.assert_allclose(cluster.reduced_centroid, [2.0, 3.0, 1.0], atol=1e-12)


def test_add_item_many_items_matches_numpy_mean() -> None:
    rng = np.random.default_rng(7)
    vectors = rng.normal(scale=3.0, size=(20, 5))
    reduced = rng.normal(scale=3.0, size=(20, 3))
    cluster = _cluster(["0"], list(vectors[0]), list(reduced[0]))

    for i in range(1, 20):
        cluster.add_item(str(i), vectors[i], reduced[i])

    np.testing.assert_allclose(cluster.centroid, vectors.mean(axis=0), atol=1e-10)
    np.testing.assert_allclose(cluster.reduced_centroid, reduced.mean(axis=0), atol=1e-10)
    assert cluster.items == [str(i) for i in range(20)]


def test_merge_gives_size_weighted_mean_and_concatenates_items() -> None:
    # Two items with mean [1, 1] (e.g. [2, 0] and [0, 2]) merged with one item [0, 3].
    left = _cluster(["a", "b"], [1.0, 1.0], [4.0, 0.0])
    right = _cluster(["c"], [0.0, 3.0], [1.0, 3.0])

    left.merge(right)

    np.testing.assert_allclose(left.centroid, [2 / 3, 5 / 3], atol=1e-12)
    np.testing.assert_allclose(left.reduced_centroid, [3.0, 1.0], atol=1e-12)
    assert left.items == ["a", "b", "c"]


def test_fitted_cluster_centroids_are_mean_of_item_embeddings() -> None:
    data = _growing_group_data(batch_size=100, big=32, small=4, batches=3)
    clusterer = DefaultOnlineClusterer[str](batch_size=100, merge_frequency=1, min_cluster_size=1)

    clusters = clusterer.fit(data.items, data.embeddings)

    assert clusters
    for cluster in clusters:
        assert isinstance(cluster, ReducedCentroidCluster)
        expected = np.mean([data.by_item[item] for item in cluster.items], axis=0)
        np.testing.assert_allclose(cluster.centroid, expected, atol=1e-6)


# --------------------------------------------------------------------------------------------------------------------
# AC5: no print remains in ml/cluster/_online.py.
# --------------------------------------------------------------------------------------------------------------------


def test_online_module_has_no_print_calls() -> None:
    tree = ast.parse(ONLINE_PATH.read_text(encoding="utf-8"))

    print_lines = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print"
    ]

    assert print_lines == []


def test_fit_writes_nothing_to_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    data = _Data()
    _round_robin(data, ["A", "B", "C"], 4 * 10 + 3)
    clusterer = DefaultOnlineClusterer[str](batch_size=10, min_cluster_size=1, n_components=64)

    clusterer.fit(data.items, data.embeddings)

    assert capsys.readouterr().out == ""


def test_large_batch_fit_writes_nothing_to_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    data = _growing_group_data(batch_size=100, big=32, small=4, batches=2)
    clusterer = DefaultOnlineClusterer[str](batch_size=100, min_cluster_size=1)

    clusterer.fit(data.items, data.embeddings)

    assert capsys.readouterr().out == ""


# --------------------------------------------------------------------------------------------------------------------
# EmbeddingDB.query fix: with fewer than 10 clusters, items still join the nearest existing cluster.
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("order", ["grouped", "round_robin"])
def test_first_batch_items_join_existing_clusters_when_fewer_than_ten_exist(order: str) -> None:
    data = _Data()
    if order == "grouped":
        data.add("A", 50)
        data.add("B", 50)
    else:
        _round_robin(data, ["A", "B"], 100)
    # A batch of 100 lets the reducer fit with the default n_components=64, and merge_frequency is large so no periodic
    # merge runs: the index holds exactly the clusters this one batch created or joined, so only query decides.
    clusterer = DefaultOnlineClusterer[str](batch_size=100, merge_frequency=100, min_cluster_size=1)

    clusterer.partial_fit(data.items, data.embeddings)

    clusters = clusterer.index.get_items()
    assert len(clusters) == 2
    assert clusterer.index.count == 2
    groups_per_cluster = sorted("".join(sorted({_group_of(item) for item in cluster.items})) for cluster in clusters)
    assert groups_per_cluster == ["A", "B"]


# --------------------------------------------------------------------------------------------------------------------
# AC1/AC2: reduced centroids stay in step with the PCA as it refits over several batches and after periodic merges.
# --------------------------------------------------------------------------------------------------------------------


def _assert_reduced_centroids_match_reducer(clusterer: DefaultOnlineClusterer[str], clusters) -> None:
    assert clusters
    for cluster in clusters:
        expected = clusterer.reducer.transform(cluster.centroid.reshape(1, -1))[0]
        np.testing.assert_allclose(cluster.reduced_centroid, expected, atol=1e-4)


def test_reduced_centroids_match_the_refitted_reducer_across_batches_and_merges() -> None:
    batch_size = 50
    data = _Data()
    x1, x2 = _pair_directions(data)
    for _ in range(6):
        for group in ("A", "B", "C"):
            data.add(group, 14)
        data.add("X1", 4, direction=x1)
        data.add("X2", 4, direction=x2)
    assert len(data.items) == 6 * batch_size
    # merge_frequency=2: batches 2, 4 and 6 are followed by a periodic merge; every batch refits the PCA.
    clusterer = _pair_clusterer(batch_size=batch_size, merge_frequency=2, min_cluster_size=1)

    for start in range(0, len(data.items), batch_size):
        _feed_batch(clusterer, data, start, start + batch_size)
        _assert_reduced_centroids_match_reducer(clusterer, clusterer.index.get_items())

    clusters = clusterer.finish()

    _assert_reduced_centroids_match_reducer(clusterer, clusters)


# --------------------------------------------------------------------------------------------------------------------
# AC2/AC3 edge cases: repeated finish, reuse after finish, and small clusters that only reach min size by merging.
# --------------------------------------------------------------------------------------------------------------------


def test_finish_twice_with_a_trailing_partial_batch_does_not_duplicate_items() -> None:
    data = _Data()
    _round_robin(data, ["A", "B", "C"], 4 * 10 + 3)
    clusterer = DefaultOnlineClusterer[str](batch_size=10, min_cluster_size=1)
    # Four full batches, then 3 items that stay pending until finish.
    for start in range(0, len(data.items), 10):
        clusterer.partial_fit(data.items[start : start + 10], data.embeddings[start : start + 10])

    first = _all_items(clusterer.finish())
    second = _all_items(clusterer.finish())

    assert sorted(first) == sorted(data.items)
    duplicates = [item for item, count in Counter(second).items() if count > 1]
    assert duplicates == []
    assert sorted(second) == sorted(first)


def test_partial_fit_after_finish_dropped_every_cluster_does_not_raise() -> None:
    data = _Data()
    _round_robin(data, ["A", "B"], 20)
    clusterer = DefaultOnlineClusterer[str](batch_size=10, min_cluster_size=50)
    clusterer.partial_fit(data.items[:10], data.embeddings[:10])
    assert clusterer.finish() == []

    clusterer.partial_fit(data.items[10:], data.embeddings[10:])  # a new full batch refits the reducer


def test_small_clusters_that_merge_at_finish_reach_min_cluster_size_and_survive() -> None:
    # X1 and X2 have 4 items each (below min_cluster_size=6) but 8 together; no periodic merge runs before finish.
    data = _pair_data(big=40, pair=4, small=6)
    clusterer = _pair_clusterer(batch_size=100, merge_frequency=100, min_cluster_size=6)
    clusterer.partial_fit(data.items, data.embeddings)
    assert "X1" in _groups_per_cluster(clusterer.index.get_items())
    assert "X2" in _groups_per_cluster(clusterer.index.get_items())

    clusters = clusterer.finish()

    assert _groups_per_cluster(clusters) == ["A", "B", "C", "D", "X1X2"]
    assert set(_cluster_of(clusters, "X1").items) == data.items_of("X1") | data.items_of("X2")


@pytest.mark.parametrize("n_components", [0, -1, -64])
def test_n_components_below_one_raises_value_error(n_components: int) -> None:
    with pytest.raises(ValueError):
        DefaultOnlineClusterer[str](n_components=n_components, batch_size=10)
