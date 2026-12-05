# pyright: reportPrivateUsage=false
"""Story 082-topics-persisted, AC2, AC4 and AC5 at the topic-model level.

``Lang3sTopicModel.read_topics`` takes a reader that returns stored ``Topic`` rows (id, name, flags, embedding,
counts) and fills in what is not stored: the reduced centroid from the model's reducer, ``min_sim_threshold`` from
config, empty ``doc_ids`` and ``keyword_counts``, ``is_existing=True``. The reducer's ``transform`` is replaced with a
deterministic projection; no model files are loaded (``config.root_dir`` points at an empty tmp dir).
"""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from lang3s.core import config
from lang3s.ml.decomposition.online import OnlineReducer
from lang3s.nlp.pipeline.topic import model as model_module
from lang3s.nlp.pipeline.topic.model import Lang3sTopicModel
from lang3s.nlp.pipeline.topic.typedefs import TopicInfo
from lang3s.nlp.schema.topic import Topic

REDUCED = 8
FULL = 16
THRESHOLD = 0.37


def _project(vectors: np.ndarray) -> np.ndarray:
    """Deterministic stand-in for the fitted reducer: the first REDUCED coordinates, scaled (so not unit length)."""
    return np.atleast_2d(np.asarray(vectors, dtype=np.float32))[:, :REDUCED] * 3.0


def _unit(v: np.ndarray) -> np.ndarray:
    return (v / np.linalg.norm(v)).astype(np.float32)


def _full(i: int, noise: float = 0.0, noise_axis: int | None = None) -> np.ndarray:
    v = np.zeros(FULL, dtype=np.float32)
    v[i] = 1.0
    if noise_axis is not None:
        v[noise_axis] = noise
    return _unit(v)


@pytest.fixture
def topic_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Lang3sTopicModel:
    monkeypatch.setattr(config, "root_dir", tmp_path)
    monkeypatch.setattr(config, "topic_model_reduced_dimension", REDUCED)
    monkeypatch.setattr(config, "topic_model_similarity_threshold", THRESHOLD)
    monkeypatch.setattr(config, "topic_model_fixed_similarity_threshold", 0.9)
    monkeypatch.setattr(config, "topic_model_batch_size", 1)
    monkeypatch.setattr(config, "topic_model_merge_frequency", 10_000)
    monkeypatch.setattr(config, "topic_model_min_support", 1)
    monkeypatch.setattr(config, "topic_model_min_document_count", 1)
    monkeypatch.setattr(model_module, "logger", MagicMock())
    m = Lang3sTopicModel()
    monkeypatch.setattr(m._reducer, "transform", _project)
    return m


def _stored(topic_id: int, name: str, embedding: np.ndarray, **kwargs) -> Topic:
    return Topic(
        id=topic_id,
        name=name,
        is_fixed=kwargs.get("is_fixed", False),
        embedding=embedding,
        sentence_count=kwargs.get("sentence_count", 20),
        document_count=kwargs.get("document_count", 6),
    )


def _reader(topics: list[Topic]):
    async def reader():
        return topics

    return reader


# ====================================================================================================================
# AC2: stored topics become TopicInfo with the non-stored fields filled in by the model
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac2_read_topics_keeps_stored_fields_and_ids(topic_model: Lang3sTopicModel):
    stored = [
        _stored(7, "economy", _full(0), is_fixed=True, sentence_count=40, document_count=9),
        _stored(12, "sports", _full(1), sentence_count=11, document_count=3),
    ]

    await topic_model.read_topics(reader=_reader(stored))

    loaded = {t.id: t for t in topic_model._topics}
    assert set(loaded) == {7, 12}
    assert all(isinstance(t, TopicInfo) for t in loaded.values())
    assert loaded[7].name == "economy"
    assert loaded[7].is_fixed is True
    assert loaded[7].sentence_count == 40
    assert loaded[7].document_count == 9
    np.testing.assert_allclose(loaded[7].embedding, _full(0))
    assert loaded[12].name == "sports"
    assert loaded[12].is_fixed is False
    assert loaded[12].sentence_count == 11
    assert loaded[12].document_count == 3
    np.testing.assert_allclose(loaded[12].embedding, _full(1))


@pytest.mark.anyio
async def test_ac2_read_topics_fills_in_the_fields_that_are_not_stored(topic_model: Lang3sTopicModel):
    embedding = _unit(np.arange(1, FULL + 1, dtype=np.float32))
    await topic_model.read_topics(reader=_reader([_stored(5, "t", embedding)]))

    (topic,) = list(topic_model._topics)
    expected = _unit(_project(embedding).ravel())
    np.testing.assert_allclose(np.ravel(topic.reduced_centroid), expected, rtol=1e-5, atol=1e-6)
    assert np.ravel(topic.reduced_centroid).shape == (REDUCED,)
    assert topic.reducer is topic_model._reducer
    assert topic.min_sim_threshold == THRESHOLD
    assert topic.doc_ids == set()
    assert topic.keyword_counts == {}
    assert topic.is_existing is True


@pytest.mark.anyio
async def test_ac2_reader_topics_that_are_already_topic_info_still_get_model_fields(topic_model: Lang3sTopicModel):
    """Even if a reader hands back TopicInfo with stale extras, only the stored fields are taken from it."""
    stale = TopicInfo(
        id=3,
        name="stale",
        embedding=_full(2),
        reduced_centroid=np.ones(REDUCED, dtype=np.float32) / np.sqrt(REDUCED),
        sentence_count=8,
        document_count=2,
        reducer=OnlineReducer(REDUCED),
        min_sim_threshold=0.99,
        doc_ids={41, 42},
        keyword_counts={"x": 3},
        is_existing=False,
    )

    await topic_model.read_topics(reader=_reader([stale]))

    (topic,) = list(topic_model._topics)
    assert topic.id == 3
    assert topic.reducer is topic_model._reducer
    assert topic.min_sim_threshold == THRESHOLD
    assert topic.doc_ids == set()
    assert topic.keyword_counts == {}
    assert topic.is_existing is True
    np.testing.assert_allclose(np.ravel(topic.reduced_centroid), _unit(_project(_full(2)).ravel()), atol=1e-6)


@pytest.mark.anyio
async def test_ac2_read_topics_with_no_stored_topics_leaves_the_model_empty(topic_model: Lang3sTopicModel):
    await topic_model.read_topics(reader=_reader([]))

    assert len(topic_model) == 0
    assert topic_model._next_doc_id == 0


# ====================================================================================================================
# AC5: after a restart, new sentences are matched against the stored topics and their ids are kept
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac5_new_sentences_match_a_loaded_topic_and_keep_its_id(topic_model: Lang3sTopicModel):
    await topic_model.read_topics(reader=_reader([_stored(7, "economy", _full(0), sentence_count=20)]))

    topic_model.partial_fit_document_sentences([_full(0, 0.05, 1)])

    topics = list(topic_model._topics)
    assert [t.id for t in topics] == [7]
    assert topics[0].sentence_count == 21
    assert topics[0].is_existing is True


@pytest.mark.anyio
async def test_ac5_a_new_topic_after_loading_does_not_reuse_a_stored_id(topic_model: Lang3sTopicModel):
    await topic_model.read_topics(reader=_reader([_stored(7, "economy", _full(0))]))

    topic_model.partial_fit_document_sentences([_full(4)])

    ids = sorted(t.id for t in topic_model._topics)  # type: ignore[type-var]
    assert 7 in ids and len(ids) == 2
    new = next(t for t in topic_model._topics if t.id != 7)
    assert new.id is not None and new.id > 7
    assert new.is_existing is False


@pytest.mark.anyio
async def test_ac5_transform_matches_documents_against_loaded_topics(topic_model: Lang3sTopicModel):
    await topic_model.read_topics(reader=_reader([_stored(7, "economy", _full(0)), _stored(12, "sports", _full(1))]))
    sentence = MagicMock()
    sentence.embedding = _full(1, 0.05, 0)
    doc = MagicMock()
    doc.text.sentences = [sentence]

    matched = topic_model.transform_one(doc, similarity_threshold=0.9)

    assert [t.id for t in matched] == [12]


# ====================================================================================================================
# AC4: if the writer fails, the model keeps its topics
# ====================================================================================================================


def _search_mock(sentences: int = 20, documents: int = 5) -> MagicMock:
    search = MagicMock()
    search.embedding_search = AsyncMock(return_value=[object()] * sentences)
    search.embedding_document_search = AsyncMock(return_value=[object()] * documents)
    return search


@pytest.mark.anyio
async def test_ac4_failed_writer_reaches_the_caller_and_the_model_keeps_its_topics(
    monkeypatch: pytest.MonkeyPatch, topic_model: Lang3sTopicModel
):
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock())
    await topic_model.read_topics(reader=_reader([_stored(7, "economy", _full(0)), _stored(12, "sports", _full(1))]))
    topic_model.partial_fit_document_sentences([_full(4)])
    before = sorted(t.id for t in topic_model._topics)  # type: ignore[type-var]

    async def failing_writer(to_update, to_remove):
        raise RuntimeError("database down")

    with pytest.raises(RuntimeError, match="database down"):
        await topic_model.write_topics(failing_writer, search=_search_mock())

    assert sorted(t.id for t in topic_model._topics) == before  # type: ignore[type-var]
    # The index still answers queries for the kept topics.
    best = topic_model._topics.find_best(_unit(_project(_full(1)).ravel()))
    assert best is not None and best.topic.id == 12


@pytest.mark.anyio
async def test_ac4_successful_write_rebuilds_from_the_returned_database_ids(
    monkeypatch: pytest.MonkeyPatch, topic_model: Lang3sTopicModel
):
    """The ids the writer returns (database ids) replace the local ids of newly inserted topics."""
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock())
    await topic_model.read_topics(reader=_reader([_stored(7, "economy", _full(0))]))
    topic_model.partial_fit_document_sentences([_full(4)])

    async def writer(to_update, to_remove):
        out = []
        for i, t in enumerate(to_update):
            out.append(t.model_copy(update={"id": t.id if t.is_existing else 500 + i, "is_existing": True}))
        return out

    await topic_model.write_topics(writer, search=_search_mock())

    ids = sorted(t.id for t in topic_model._topics)  # type: ignore[type-var]
    assert 7 in ids and any(i >= 500 for i in ids)
    assert all(t.is_existing for t in topic_model._topics)


# ====================================================================================================================
# AC5: the reducer is saved after a successful write so a restarted model can transform the stored topics
# ====================================================================================================================


@pytest.fixture
def fresh_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A real (unpatched) model setup on an empty root dir; returns the reducer file path."""
    monkeypatch.setattr(config, "root_dir", tmp_path)
    monkeypatch.setattr(config, "topic_model_reduced_dimension", REDUCED)
    monkeypatch.setattr(config, "topic_model_similarity_threshold", THRESHOLD)
    monkeypatch.setattr(model_module, "logger", MagicMock())
    return config.models_dir / "topic_reducer.npz"


def _fit(model: Lang3sTopicModel) -> np.ndarray:
    data = np.random.default_rng(0).standard_normal((40, FULL)).astype(np.float32)
    model._reducer.fit_batch(data)
    return data


def test_ac5_save_reducer_writes_the_fitted_reducer_under_models_dir(fresh_root: Path):
    config.models_dir.mkdir(parents=True, exist_ok=True)
    m = Lang3sTopicModel()
    data = _fit(m)

    m.save_reducer()

    assert fresh_root.is_file()
    loaded = OnlineReducer.load(fresh_root)
    assert loaded.fitted is True
    np.testing.assert_allclose(loaded.transform(data[:3]), m._reducer.transform(data[:3]), rtol=1e-5, atol=1e-5)


def test_ac5_save_reducer_creates_models_dir_when_missing(fresh_root: Path):
    assert not config.models_dir.exists()
    m = Lang3sTopicModel()
    _fit(m)

    m.save_reducer()

    assert fresh_root.is_file()


def test_ac5_save_reducer_overwrites_an_older_saved_reducer(fresh_root: Path):
    config.models_dir.mkdir(parents=True, exist_ok=True)
    first = Lang3sTopicModel()
    _fit(first)
    first.save_reducer()

    second = Lang3sTopicModel()
    data = np.random.default_rng(1).standard_normal((40, FULL)).astype(np.float32) * 5.0
    second._reducer.fit_batch(data)
    second.save_reducer()

    loaded = OnlineReducer.load(fresh_root)
    np.testing.assert_allclose(loaded.transform(data[:3]), second._reducer.transform(data[:3]), rtol=1e-5, atol=1e-5)


def test_ac5_save_reducer_with_an_unfitted_reducer_writes_nothing_and_does_not_raise(fresh_root: Path):
    config.models_dir.mkdir(parents=True, exist_ok=True)
    m = Lang3sTopicModel()
    assert m._reducer.fitted is False

    m.save_reducer()

    assert not fresh_root.exists()
    assert list(config.models_dir.iterdir()) == []


def test_ac5_save_reducer_unfitted_keeps_a_previously_saved_reducer(fresh_root: Path):
    """An unfitted model (e.g. nothing was fitted since startup) must not delete or clobber the stored reducer."""
    config.models_dir.mkdir(parents=True, exist_ok=True)
    fitted = Lang3sTopicModel()
    _fit(fitted)
    fitted.save_reducer()
    before = fresh_root.read_bytes()

    unfitted = Lang3sTopicModel()
    unfitted._reducer = OnlineReducer(REDUCED)
    unfitted.save_reducer()

    assert fresh_root.read_bytes() == before


@pytest.mark.anyio
async def test_ac5_restarted_model_loads_the_saved_reducer_and_reads_stored_topics(fresh_root: Path):
    config.models_dir.mkdir(parents=True, exist_ok=True)
    before_restart = Lang3sTopicModel()
    _fit(before_restart)
    before_restart.save_reducer()
    embedding = _unit(np.arange(1, FULL + 1, dtype=np.float32))
    expected = _unit(before_restart._reducer.transform(embedding.reshape(1, -1))[0])

    restarted = Lang3sTopicModel()
    assert restarted._reducer.fitted is True
    await restarted.read_topics(reader=_reader([_stored(7, "economy", embedding)]))

    (topic,) = list(restarted._topics)
    assert topic.id == 7
    assert topic.is_existing is True
    assert topic.reducer is restarted._reducer
    np.testing.assert_allclose(np.ravel(topic.reduced_centroid), expected, rtol=1e-5, atol=1e-5)


# ====================================================================================================================
# AC4 (review C2): a failed write must not lose topics that were pruned for low support before the writer ran.
# The model recounts support, prunes under-supported topics and renames topics on working copies; it replaces its
# topics and clears ``_to_remove`` only after the writer succeeds.
# ====================================================================================================================


def _support_search(counts: dict[int, tuple[int, int]]) -> MagicMock:
    """A search double whose sentence/document counts depend on which basis axis the topic embedding points along."""

    def _axis(embedding) -> int:
        return int(np.argmax(np.asarray(embedding)))

    async def embedding_search(*, embedding, **kwargs):
        return [object()] * counts.get(_axis(embedding), (0, 0))[0]

    async def embedding_document_search(*, embedding, **kwargs):
        return [f"doc-{i}" for i in range(counts.get(_axis(embedding), (0, 0))[1])]

    search = MagicMock()
    search.embedding_search = AsyncMock(side_effect=embedding_search)
    search.embedding_document_search = AsyncMock(side_effect=embedding_document_search)
    return search


async def _renaming_names(topics, search=None, **kwargs):
    """Stand-in for generate_topic_names that renames every topic it is given (as the real one does)."""
    for topic in topics:
        topic.name = f"renamed-{topic.id}"


def _snapshot(model: Lang3sTopicModel) -> dict[int, tuple]:
    return {
        t.id: (t.name, t.is_fixed, t.sentence_count, t.document_count, set(t.doc_ids), t.is_existing)  # type: ignore[misc]
        for t in model._topics
    }


async def _model_with_an_under_supported_topic(model: Lang3sTopicModel) -> None:
    """Topic 7 (axis 0) is well supported; topic 12 (axis 1) gets a new sentence, so it has doc_ids, but the search
    finds no support for it, so a write prunes it."""
    await model.read_topics(reader=_reader([_stored(7, "economy", _full(0)), _stored(12, "sports", _full(1))]))
    model.partial_fit_document_sentences([_full(1, 0.05, 0)])
    assert 0 in next(t for t in model._topics if t.id == 12).doc_ids


@pytest.mark.anyio
async def test_c2_failed_write_keeps_an_under_supported_topic_and_all_topic_fields(
    monkeypatch: pytest.MonkeyPatch, topic_model: Lang3sTopicModel
):
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock(side_effect=_renaming_names))
    await _model_with_an_under_supported_topic(topic_model)
    before = _snapshot(topic_model)
    assert set(before) == {7, 12}

    async def failing_writer(to_update, to_remove):
        raise RuntimeError("database down")

    with pytest.raises(RuntimeError, match="database down"):
        await topic_model.write_topics(failing_writer, search=_support_search({0: (20, 5), 1: (0, 0)}))

    assert _snapshot(topic_model) == before
    assert topic_model._to_remove == []
    # The index still answers queries for every kept topic, including the under-supported one.
    for topic_id, axis in ((7, 0), (12, 1)):
        best = topic_model._topics.find_best(_unit(_project(_full(axis)).ravel()))
        assert best is not None and best.topic.id == topic_id


@pytest.mark.anyio
async def test_c2_failed_write_leaves_an_earlier_pending_removal_list_unchanged(
    monkeypatch: pytest.MonkeyPatch, topic_model: Lang3sTopicModel
):
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock(side_effect=_renaming_names))
    await _model_with_an_under_supported_topic(topic_model)
    merged_away = TopicInfo(
        id=30,
        name="merged-away",
        embedding=_full(5),
        reduced_centroid=_unit(_project(_full(5)).ravel()),
        reducer=topic_model._reducer,
        min_sim_threshold=THRESHOLD,
        is_existing=True,
    )
    topic_model._to_remove = [merged_away]

    async def failing_writer(to_update, to_remove):
        raise RuntimeError("database down")

    with pytest.raises(RuntimeError):
        await topic_model.write_topics(failing_writer, search=_support_search({0: (20, 5), 1: (0, 0)}))

    assert [t.id for t in topic_model._to_remove] == [30]
    assert topic_model._to_remove[0] is merged_away
    assert {t.id for t in topic_model._topics} == {7, 12}


@pytest.mark.anyio
async def test_c2_failed_naming_keeps_the_model_unchanged(
    monkeypatch: pytest.MonkeyPatch, topic_model: Lang3sTopicModel
):
    """A failure after pruning but before the writer (here: naming) also leaves the model's topics intact."""

    async def rename_then_fail(topics, search=None, **kwargs):
        await _renaming_names(topics)
        raise RuntimeError("llm down")

    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock(side_effect=rename_then_fail))
    await _model_with_an_under_supported_topic(topic_model)
    before = _snapshot(topic_model)
    writer = AsyncMock()

    with pytest.raises(RuntimeError, match="llm down"):
        await topic_model.write_topics(writer, search=_support_search({0: (20, 5), 1: (0, 0)}))

    writer.assert_not_awaited()
    assert _snapshot(topic_model) == before
    assert topic_model._to_remove == []


@pytest.mark.anyio
async def test_c2_successful_write_removes_the_under_supported_topic_and_passes_recounted_counts(
    monkeypatch: pytest.MonkeyPatch, topic_model: Lang3sTopicModel
):
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock(side_effect=_renaming_names))
    await _model_with_an_under_supported_topic(topic_model)
    merged_away = TopicInfo(
        id=30,
        name="merged-away",
        embedding=_full(5),
        reduced_centroid=_unit(_project(_full(5)).ravel()),
        reducer=topic_model._reducer,
        min_sim_threshold=THRESHOLD,
        is_existing=True,
    )
    topic_model._to_remove = [merged_away]
    seen: dict[str, list] = {}

    async def writer(to_update, to_remove):
        to_update = list(to_update)
        seen["update"] = [(t.id, t.name, t.sentence_count, t.document_count) for t in to_update]
        seen["remove"] = sorted(t.id for t in to_remove)  # type: ignore[type-var]
        return [t.model_copy(update={"is_existing": True}) for t in to_update]

    await topic_model.write_topics(writer, search=_support_search({0: (20, 5), 1: (0, 0)}))

    assert seen["update"] == [(7, "renamed-7", 20, 5)]
    assert seen["remove"] == [12, 30]
    assert {t.id for t in topic_model._topics} == {7}
    assert topic_model._to_remove == []
    (kept,) = list(topic_model._topics)
    assert kept.sentence_count == 20 and kept.document_count == 5 and kept.name == "renamed-7"


@pytest.mark.anyio
async def test_c2_a_fixed_topic_without_support_is_written_not_removed(
    monkeypatch: pytest.MonkeyPatch, topic_model: Lang3sTopicModel
):
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock())
    await topic_model.read_topics(reader=_reader([_stored(7, "curated", _full(0), is_fixed=True)]))
    seen: dict[str, list] = {}

    async def writer(to_update, to_remove):
        to_update = list(to_update)
        seen["update"] = [(t.id, t.sentence_count, t.document_count) for t in to_update]
        seen["remove"] = [t.id for t in to_remove]
        return to_update

    await topic_model.write_topics(writer, search=_support_search({}))

    assert seen == {"update": [(7, 0, 0)], "remove": []}
    assert {t.id for t in topic_model._topics} == {7}


# ====================================================================================================================
# AC5 (review T5): transform_one returns a topic once even when several sentences match it
# ====================================================================================================================


@pytest.mark.anyio
async def test_t5_transform_one_returns_a_topic_once_when_two_sentences_match_it(topic_model: Lang3sTopicModel):
    await topic_model.read_topics(reader=_reader([_stored(7, "economy", _full(0)), _stored(12, "sports", _full(1))]))
    first, second = MagicMock(), MagicMock()
    first.embedding = _full(1, 0.05, 0)
    second.embedding = _full(1, 0.02, 2)
    doc = MagicMock()
    doc.text.sentences = [first, second]

    matched = topic_model.transform_one(doc, similarity_threshold=0.9)

    assert [t.id for t in matched] == [12]


# ====================================================================================================================
# AC2 (review T3): stored halfvec embeddings come back as float16 arrays and are loaded as float32
# ====================================================================================================================


@pytest.mark.anyio
async def test_t3_read_topics_casts_a_float16_stored_embedding_to_float32(topic_model: Lang3sTopicModel):
    half = _full(2, 0.3, 3).astype(np.float16)
    stored = Topic(id=4, name="half", embedding=half)
    assert stored.embedding.dtype == np.float16

    await topic_model.read_topics(reader=_reader([stored]))

    (topic,) = list(topic_model._topics)
    assert topic.embedding.dtype == np.float32
    np.testing.assert_array_equal(topic.embedding, half.astype(np.float32))
    np.testing.assert_allclose(
        np.ravel(topic.reduced_centroid), _unit(_project(half.astype(np.float32)).ravel()), rtol=1e-5, atol=1e-6
    )


# ====================================================================================================================
# AC5 (review D1): saving the reducer is atomic, so a failed save never corrupts an earlier saved reducer
# ====================================================================================================================


def test_d1_failed_reducer_save_keeps_the_previous_file_and_leaves_no_temp_files(
    monkeypatch: pytest.MonkeyPatch, fresh_root: Path
):
    config.models_dir.mkdir(parents=True, exist_ok=True)
    first = Lang3sTopicModel()
    _fit(first)
    first.save_reducer()
    before = fresh_root.read_bytes()

    second = Lang3sTopicModel()
    second._reducer.fit_batch(np.random.default_rng(1).standard_normal((40, FULL)).astype(np.float32) * 5.0)

    def partial_save(self, model_file):
        with open(model_file, "wb") as fh:
            fh.write(b"PK\x03\x04 truncated")
        raise OSError("No space left on device")

    monkeypatch.setattr(OnlineReducer, "save", partial_save)

    with pytest.raises(OSError, match="No space left on device"):
        second.save_reducer()

    assert fresh_root.read_bytes() == before
    assert sorted(p.name for p in config.models_dir.iterdir()) == [fresh_root.name]
    assert OnlineReducer.load(fresh_root).fitted is True


def test_d1_failed_first_reducer_save_leaves_no_files(monkeypatch: pytest.MonkeyPatch, fresh_root: Path):
    m = Lang3sTopicModel()
    _fit(m)

    def partial_save(self, model_file):
        with open(model_file, "wb") as fh:
            fh.write(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(OnlineReducer, "save", partial_save)

    with pytest.raises(OSError, match="disk full"):
        m.save_reducer()

    assert not fresh_root.exists()
    assert list(config.models_dir.iterdir()) == []
