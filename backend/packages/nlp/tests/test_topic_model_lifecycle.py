# pyright: reportPrivateUsage=false
"""Tests for Lang3sTopicModel lifecycle (story 033): ``_merge_topics`` is all-or-nothing (topic set, ``_to_remove``
and the hnswlib index are unchanged when it fails partway, and the error reaches the caller), and
``_next_doc_id`` is derived from document ids, never topic ids. Uses a small real TopicCollection; no models are
loaded (``config.root_dir`` points at an empty tmp dir so no reducer file is found)."""

from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from lang3s.core import config
from lang3s.ml.decomposition.online import OnlineReducer
from lang3s.nlp.pipeline.topic import model as model_module
from lang3s.nlp.pipeline.topic.model import Lang3sTopicModel
from lang3s.nlp.pipeline.topic.typedefs import TopicCollection, TopicInfo

DIM = 8
MODEL_PATH = Path(model_module.__file__).resolve()


class _MergeFailure(RuntimeError):
    """Injected failure raised partway through a merge."""


def _unit(v: np.ndarray) -> np.ndarray:
    return (v / np.linalg.norm(v)).astype(np.float32)


def _basis(i: int, noise: float = 0.0, noise_axis: int | None = None) -> np.ndarray:
    v = np.zeros(DIM, dtype=np.float32)
    v[i] = 1.0
    if noise_axis is not None:
        v[noise_axis] = noise
    return _unit(v)


@pytest.fixture
def topic_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Lang3sTopicModel:
    monkeypatch.setattr(config, "root_dir", tmp_path)
    monkeypatch.setattr(config, "topic_model_reduced_dimension", DIM)
    monkeypatch.setattr(config, "topic_model_merge_similarity_threshold", 0.9)
    monkeypatch.setattr(config, "topic_model_merge_fixed_similarity_threshold", 0.95)
    monkeypatch.setattr(config, "topic_model_min_support", 5)
    monkeypatch.setattr(config, "topic_model_min_document_count", 2)
    monkeypatch.setattr(model_module, "logger", MagicMock())
    return Lang3sTopicModel()


def _topic(topic_id: int, centroid: np.ndarray, doc_ids: set[int], reducer: OnlineReducer) -> TopicInfo:
    return TopicInfo(
        id=topic_id,
        name=f"topic-{topic_id}",
        embedding=centroid.copy(),
        reduced_centroid=centroid.copy(),
        sentence_count=20,
        document_count=5,
        doc_ids=set(doc_ids),
        reducer=reducer,
        min_sim_threshold=0.45,
        is_existing=True,
        last_updated=datetime(2026, 1, 1),
        keyword_counts={f"kw{topic_id}": topic_id + 1},
    )


@pytest.fixture
def populated(topic_model: Lang3sTopicModel) -> Lang3sTopicModel:
    """Five topics: (0, 1) and (2, 3) are near-duplicates that should merge; 4 stands alone. One topic is already
    queued in ``_to_remove``."""
    reducer = topic_model._reducer
    topics = [
        _topic(0, _basis(0), {1, 2}, reducer),
        _topic(1, _basis(0, 0.05, 7), {3}, reducer),
        _topic(2, _basis(1), {4, 5}, reducer),
        _topic(3, _basis(1, 0.05, 6), {6}, reducer),
        _topic(4, _basis(2), {7}, reducer),
    ]
    for t in topics:
        topic_model._topics.add_topic(t)
    topic_model._to_remove = [_topic(99, _basis(3), {8}, reducer)]
    return topic_model


def _snapshot_topic(t: TopicInfo) -> dict:
    return {
        "id": t.id,
        "name": t.name,
        "is_fixed": t.is_fixed,
        "is_existing": t.is_existing,
        "embedding": np.array(t.embedding, copy=True),
        "reduced_centroid": np.array(t.reduced_centroid, copy=True),
        "sentence_count": t.sentence_count,
        "document_count": t.document_count,
        "doc_ids": set(t.doc_ids),
        "keyword_counts": dict(t.keyword_counts),
        "last_updated": t.last_updated,
    }


def _index_view(collection: TopicCollection, probes: list[np.ndarray]) -> list[tuple[int | None, list[int]]]:
    """What the index returns for each probe: the best label, and every label above a permissive threshold."""
    view = []
    for p in probes:
        best = collection.find_best(p)
        n_best = collection.find_n_best(p, similarity_threshold=-1.0, k=50)
        view.append((None if best is None else best.topic.id, sorted(n.topic.id for n in n_best)))  # type: ignore
    return view


def _snapshot(m: Lang3sTopicModel, probes: list[np.ndarray]) -> dict:
    return {
        "topics": sorted((_snapshot_topic(t) for t in m._topics), key=lambda s: s["id"]),
        "to_remove": [_snapshot_topic(t) for t in m._to_remove],
        "len": len(m._topics),
        "index": _index_view(m._topics, probes),
    }


def _assert_same_snapshot(before: dict, after: dict) -> None:
    assert after["len"] == before["len"]
    assert [t["id"] for t in after["topics"]] == [t["id"] for t in before["topics"]]
    assert [t["id"] for t in after["to_remove"]] == [t["id"] for t in before["to_remove"]]
    for b, a in zip(before["topics"] + before["to_remove"], after["topics"] + after["to_remove"]):
        for key in ("embedding", "reduced_centroid"):
            np.testing.assert_array_equal(a[key], b[key], err_msg=f"topic {b['id']} {key} changed")
        for key in b:
            if key not in ("embedding", "reduced_centroid"):
                assert a[key] == b[key], f"topic {b['id']} {key} changed: {b[key]!r} -> {a[key]!r}"
    assert after["index"] == before["index"]


def _fail_on_call(monkeypatch: pytest.MonkeyPatch, owner: object, name: str, fail_at: int) -> None:
    """Wrap ``owner.name`` so it works normally until call number ``fail_at``, which raises _MergeFailure."""
    original = getattr(owner, name)
    calls = {"n": 0}

    def wrapper(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] >= fail_at:
            raise _MergeFailure(f"{name} failed on call {calls['n']}")
        return original(*args, **kwargs)

    monkeypatch.setattr(owner, name, wrapper)


def _inject_failure(monkeypatch: pytest.MonkeyPatch, m: Lang3sTopicModel, where: str) -> None:
    if where == "TopicInfo.merge":
        # The first pair (0, 1) merges, the second pair (2, 3) fails.
        _fail_on_call(monkeypatch, TopicInfo, "merge", fail_at=2)
    elif where == "TopicCollection.rebuild":
        # Installed after fixture setup, so only calls made during the merge count: the final index build (right
        # before the swap) fails.
        _fail_on_call(monkeypatch, TopicCollection, "rebuild", fail_at=1)
    elif where == "_has_enough_support":
        # Support for topic 0 (after merging 1 into it) is checked, then the check for topic 2 fails.
        _fail_on_call(monkeypatch, m, "_has_enough_support", fail_at=2)
    else:  # pragma: no cover
        raise AssertionError(where)


FAILURE_POINTS = ["TopicInfo.merge", "TopicCollection.rebuild", "_has_enough_support"]


@pytest.mark.parametrize("where", FAILURE_POINTS)
def test_merge_failure_reaches_caller(monkeypatch: pytest.MonkeyPatch, populated: Lang3sTopicModel, where: str):
    """AC4: when _merge_topics fails partway through, the error propagates to the caller."""
    _inject_failure(monkeypatch, populated, where)
    with pytest.raises(_MergeFailure):
        populated._merge_topics()


@pytest.mark.parametrize("where", FAILURE_POINTS)
def test_merge_failure_leaves_topics_to_remove_and_index_unchanged(
    monkeypatch: pytest.MonkeyPatch, populated: Lang3sTopicModel, where: str
):
    """AC4: after a partial merge fails, the topic set (every field), _to_remove and the index match the state
    before the merge started."""
    probes = [np.array(t.reduced_centroid, copy=True) for t in populated._topics]
    before = _snapshot(populated, probes)
    collection_before = populated._topics

    _inject_failure(monkeypatch, populated, where)
    try:
        populated._merge_topics()
    except _MergeFailure:
        pass

    after = _snapshot(populated, probes)
    _assert_same_snapshot(before, after)
    # The model still holds a usable collection (either the untouched original or an equivalent one).
    assert populated._topics is collection_before or len(populated._topics) == before["len"]


@pytest.mark.parametrize("where", FAILURE_POINTS)
def test_merge_failure_leaves_merge_docs_unchanged(
    monkeypatch: pytest.MonkeyPatch, populated: Lang3sTopicModel, where: str
):
    """AC4: a failed merge does not reset the _merge_docs counter (it is reset only once the merge has succeeded)."""
    populated._merge_docs = 5
    _inject_failure(monkeypatch, populated, where)
    with pytest.raises(_MergeFailure):
        populated._merge_topics()
    assert populated._merge_docs == 5


def test_successful_merge_resets_merge_docs(populated: Lang3sTopicModel):
    """AC4 (happy path): a successful merge resets the _merge_docs counter to 0."""
    populated._merge_docs = 5
    populated._merge_topics()
    assert populated._merge_docs == 0


class _CallCounter:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, owner: object, name: str):
        self.count = 0
        original = getattr(owner, name)

        def wrapper(*args, **kwargs):
            self.count += 1
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, wrapper)


def test_merge_builds_working_index_once(monkeypatch: pytest.MonkeyPatch, populated: Lang3sTopicModel):
    """AC4 (design, review D1): _merge_topics merges the copied topics directly and builds the new index only once,
    at the end: it never calls TopicCollection.merge_topics or add_topic, and calls TopicCollection.rebuild exactly
    once. The merge result is unchanged."""
    merge_topics = _CallCounter(monkeypatch, TopicCollection, "merge_topics")
    add_topic = _CallCounter(monkeypatch, TopicCollection, "add_topic")
    rebuild = _CallCounter(monkeypatch, TopicCollection, "rebuild")

    populated._merge_topics()

    assert merge_topics.count == 0
    assert add_topic.count == 0
    assert rebuild.count == 1
    assert sorted(t.id for t in populated._topics) == [0, 2, 4]  # type: ignore
    assert sorted(t.id for t in populated._to_remove) == [1, 3, 99]  # type: ignore


def test_partial_fit_propagates_merge_failure(monkeypatch: pytest.MonkeyPatch, populated: Lang3sTopicModel):
    """AC4: when a batch triggers a merge from partial_fit_document_sentences (via _partial_fit_batch), the merge
    error reaches the caller instead of being swallowed."""
    monkeypatch.setattr(config, "topic_model_batch_size", 1)
    monkeypatch.setattr(config, "topic_model_merge_frequency", 1)
    # No reducer model is loaded in tests: use an identity transform so the batch can be processed.
    monkeypatch.setattr(populated._reducer, "transform", lambda vectors: np.asarray(vectors, dtype=np.float32))
    _inject_failure(monkeypatch, populated, "TopicInfo.merge")

    with pytest.raises(_MergeFailure):
        populated.partial_fit_document_sentences([_basis(5)])


def test_flush_propagates_merge_failure(monkeypatch: pytest.MonkeyPatch, populated: Lang3sTopicModel):
    """AC4: the merge error reaches flush's caller (the worker logs it) instead of being swallowed."""
    _inject_failure(monkeypatch, populated, "TopicInfo.merge")
    with pytest.raises(_MergeFailure):
        populated.flush()


def test_merge_failure_does_not_print_traceback(
    monkeypatch: pytest.MonkeyPatch, populated: Lang3sTopicModel, capsys: pytest.CaptureFixture[str]
):
    """AC4: a failed merge does not print a traceback to stdout or stderr (model.logger is mocked)."""
    _inject_failure(monkeypatch, populated, "TopicInfo.merge")
    try:
        populated._merge_topics()
    except _MergeFailure:
        pass
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Traceback" not in captured.err


def test_model_module_does_not_use_traceback_print_exc():
    """AC4: errors go to the caller and the logger, never traceback.print_exc."""
    assert "print_exc" not in MODEL_PATH.read_text()


def test_successful_merge_still_merges(populated: Lang3sTopicModel):
    """AC4 (happy path): a merge that succeeds still combines near-duplicate topics and queues merged existing
    topics for removal."""
    populated._merge_topics()

    ids = sorted(t.id for t in populated._topics)  # type: ignore
    assert ids == [0, 2, 4]
    by_id = {t.id: t for t in populated._topics}
    assert by_id[0].sentence_count == 40
    assert by_id[0].doc_ids == {1, 2, 3}
    assert by_id[2].sentence_count == 40
    assert by_id[2].doc_ids == {4, 5, 6}
    assert by_id[4].sentence_count == 20
    assert sorted(t.id for t in populated._to_remove) == [1, 3, 99]  # type: ignore

    # The index reflects the merged set: merged-away topics are no longer returned.
    hits = populated._topics.find_n_best(_basis(0, 0.05, 7), similarity_threshold=-1.0, k=50)
    assert sorted(n.topic.id for n in hits) == [0, 2, 4]  # type: ignore
    best = populated._topics.find_best(_basis(0, 0.05, 7))
    assert best is not None and best.topic.id == 0
    assert populated._merge_docs == 0


def test_successful_merge_drops_unsupported_existing_topic(populated: Lang3sTopicModel):
    """AC4 (happy path): an existing topic without enough support is removed and queued in _to_remove."""
    weak = next(t for t in populated._topics if t.id == 4)
    weak.sentence_count = 1
    weak.document_count = 0

    populated._merge_topics()

    assert sorted(t.id for t in populated._topics) == [0, 2]  # type: ignore
    assert sorted(t.id for t in populated._to_remove) == [1, 3, 4, 99]  # type: ignore


def _search_mock() -> MagicMock:
    search = MagicMock()
    search.embedding_search = AsyncMock(return_value=[object()] * 20)
    search.embedding_document_search = AsyncMock(return_value=[object()] * 5)
    return search


def _writer_returning(topics: list[TopicInfo]):
    async def writer(to_update, to_remove):
        return topics

    return writer


@pytest.mark.anyio
async def test_write_topics_sets_next_doc_id_from_doc_ids_not_topic_ids(
    monkeypatch: pytest.MonkeyPatch, populated: Lang3sTopicModel
):
    """AC5: topics written back with large ids but small doc ids leave _next_doc_id derived from the doc ids."""
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock())
    reducer = populated._reducer
    written = [_topic(1000, _basis(0), {3, 4}, reducer), _topic(1001, _basis(1), {2}, reducer)]
    populated._next_doc_id = 0

    await populated.write_topics(_writer_returning(written), search=_search_mock())

    assert populated._next_doc_id == 5
    assert populated._next_doc_id <= 1000


@pytest.mark.anyio
async def test_write_topics_keeps_larger_next_doc_id(monkeypatch: pytest.MonkeyPatch, populated: Lang3sTopicModel):
    """AC5 (boundary): a _next_doc_id already above every doc id is left unchanged, never bumped to topic id + 1."""
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock())
    written = [_topic(1000, _basis(0), {3, 4}, populated._reducer)]
    populated._next_doc_id = 50

    await populated.write_topics(_writer_returning(written), search=_search_mock())

    assert populated._next_doc_id == 50


@pytest.mark.anyio
async def test_write_topics_without_doc_ids_leaves_next_doc_id(
    monkeypatch: pytest.MonkeyPatch, populated: Lang3sTopicModel
):
    """AC5 (edge): written topics with no doc ids do not move _next_doc_id."""
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock())
    written = [_topic(1000, _basis(0), set(), populated._reducer)]
    populated._next_doc_id = 7

    await populated.write_topics(_writer_returning(written), search=_search_mock())

    assert populated._next_doc_id == 7
    assert sorted(t.id for t in populated._topics) == [1000]  # type: ignore


@pytest.mark.anyio
async def test_read_topics_sets_next_doc_id_from_doc_ids(
    monkeypatch: pytest.MonkeyPatch, topic_model: Lang3sTopicModel
):
    """AC5 (guard): read_topics never derives _next_doc_id from topic ids. Story 082: stored topics carry no doc ids
    (the reader returns plain Topic rows), so _next_doc_id stays where it was."""
    from lang3s.nlp.schema.topic import Topic

    monkeypatch.setattr(topic_model._reducer, "transform", lambda vectors: np.atleast_2d(vectors).astype(np.float32))
    stored = [
        Topic(id=1000, name="topic-1000", embedding=_basis(0), sentence_count=20, document_count=5),
        Topic(id=2000, name="topic-2000", embedding=_basis(1), sentence_count=20, document_count=5),
    ]

    async def reader():
        return stored

    await topic_model.read_topics(reader=reader)

    assert topic_model._next_doc_id == 0
    assert sorted(t.id for t in topic_model._topics) == [1000, 2000]  # type: ignore
