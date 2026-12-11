# pyright: reportPrivateUsage=false
"""Story 102-topic-worker-reset-on-delete-all, at the topic-model level.

Interface under test (agreed design, human-approved): ``Lang3sTopicModel.reset() -> None`` drops every topic, the
pending removals (``_to_remove``) and the batch state (``_batch``, ``_batch_ids``, ``_batch_keyphrases``,
``_batch_docs``, ``_merge_docs``), sets ``_next_doc_id`` to 0, and replaces ``_reducer`` with a fresh, unfitted
``OnlineReducer(config.topic_model_reduced_dimension)``. It never reads ``topic_reducer.npz``: a reducer file still on
disk is not loaded. The same model instance keeps working afterwards.

Story ACs covered here:
- AC2: the worker's model drops its in-memory topics and reducer (``reset`` itself; the worker wiring is tested in
  ``backend/packages/services/tests/test_topic_worker.py``).
- AC3: after a reset, ``write_topics`` passes the writer only topics learned from data added after the reset and no
  topic (and no removal) from before it.

No models are loaded: ``config.root_dir`` points at a tmp dir, the reducer is a small real IncrementalPCA, and topic
naming is mocked.
"""

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from lang3s.core import config
from lang3s.ml.decomposition.online import OnlineReducer
from lang3s.nlp.pipeline.topic import model as model_module
from lang3s.nlp.pipeline.topic.model import REDUCER_FILE_NAME, Lang3sTopicModel
from lang3s.nlp.pipeline.topic.typedefs import TopicInfo
from lang3s.nlp.schema.topic import Topic

REDUCED = 8
FULL = 16
THRESHOLD = 0.37

PRE_RESET_IDS = {7, 12}
PRE_RESET_NAMES = {"economy", "sports", "queued-for-removal"}


def _unit(v: np.ndarray) -> np.ndarray:
    return (v / np.linalg.norm(v)).astype(np.float32)


def _full(i: int, noise: float = 0.0, noise_axis: int | None = None) -> np.ndarray:
    v = np.zeros(FULL, dtype=np.float32)
    v[i] = 1.0
    if noise_axis is not None:
        v[noise_axis] = noise
    return _unit(v)


def _fitted_reducer() -> OnlineReducer:
    reducer = OnlineReducer(reduced_dimensions=REDUCED)
    reducer.fit_batch(np.random.default_rng(0).standard_normal((40, FULL)).astype(np.float32))
    return reducer


@pytest.fixture
def reducer_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A fitted reducer saved under ``config.models_dir`` (as the worker leaves it after a finalize)."""
    monkeypatch.setattr(config, "root_dir", tmp_path)
    monkeypatch.setattr(config, "topic_model_reduced_dimension", REDUCED)
    monkeypatch.setattr(config, "topic_model_similarity_threshold", THRESHOLD)
    monkeypatch.setattr(config, "topic_model_fixed_similarity_threshold", 0.9)
    # Batches are only processed on flush, so a whole document set is fitted at once.
    monkeypatch.setattr(config, "topic_model_batch_size", 10_000)
    monkeypatch.setattr(config, "topic_model_merge_frequency", 10_000)
    monkeypatch.setattr(config, "topic_model_merge_similarity_threshold", 0.9)
    monkeypatch.setattr(config, "topic_model_merge_fixed_similarity_threshold", 0.95)
    monkeypatch.setattr(config, "topic_model_min_support", 1)
    monkeypatch.setattr(config, "topic_model_min_document_count", 1)
    monkeypatch.setattr(model_module, "logger", MagicMock())
    config.models_dir.mkdir(parents=True, exist_ok=True)
    path = config.models_dir / REDUCER_FILE_NAME
    _fitted_reducer().save(path)
    return path


def _stored(topic_id: int, name: str, embedding: np.ndarray) -> Topic:
    return Topic(id=topic_id, name=name, is_fixed=False, embedding=embedding, sentence_count=20, document_count=6)


def _reader(topics: list[Topic]):
    async def reader():
        return topics

    return reader


@pytest.fixture
async def loaded(reducer_file: Path) -> Lang3sTopicModel:
    """A model that loaded the fitted reducer from disk and the stored topics, with a removal queued and a pending
    batch, as the worker's model looks before a reset."""
    model = Lang3sTopicModel()
    assert model._reducer.fitted, "the fixture expects the saved reducer to be loaded"
    await model.read_topics(reader=_reader([_stored(7, "economy", _full(0)), _stored(12, "sports", _full(1))]))
    queued = next(iter(model._topics)).model_copy(update={"id": 99, "name": "queued-for-removal"})
    model._to_remove = [queued]
    # A pending, unprocessed document in the batch.
    model.partial_fit_document_sentences([_full(0, 0.05, 2), _full(0, 0.05, 3)], ["inflation"])
    model._next_doc_id = 41
    model._merge_docs = 3
    assert len(model) == 2
    assert model._batch and model._batch_ids and model._batch_keyphrases and model._batch_docs == 1
    return model


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _search_mock(sentences: int = 20, documents: int = 5) -> MagicMock:
    search = MagicMock()
    search.embedding_search = AsyncMock(return_value=[object()] * sentences)
    search.embedding_document_search = AsyncMock(return_value=[object()] * documents)
    return search


class _RecordingWriter:
    """A TopicWriter that records what it is given and hands the topics back with database ids."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, to_update, to_remove):
        to_update = list(to_update)
        self.calls.append({"to_update": to_update, "to_remove": list(to_remove)})
        return [t.model_copy(update={"id": 500 + i, "is_existing": True}) for i, t in enumerate(to_update)]


def _new_documents(model: Lang3sTopicModel) -> None:
    """Post-reset documents: two tight clusters (around axis 0, where the old "economy" topic was, and axis 5), with
    enough sentences that the first batch fits the fresh reducer."""
    rng = np.random.default_rng(7)
    for axis, keyword in ((0, "budget"), (5, "weather")):
        for _ in range(2):
            sentences = [_unit(_full(axis) + rng.normal(0, 0.02, FULL).astype(np.float32)) for _ in range(6)]
            model.partial_fit_document_sentences(sentences, [keyword])


# ====================================================================================================================
# AC2: reset drops the in-memory topics, removals, batch and reducer, on the same instance
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac2_reset_drops_every_topic(loaded: Lang3sTopicModel):
    result = loaded.reset()

    assert result is None
    assert len(loaded) == 0
    assert loaded.topics == []
    assert list(loaded._topics) == []
    for topic_id in PRE_RESET_IDS:
        assert topic_id not in loaded._topics


@pytest.mark.anyio
async def test_ac2_reset_drops_pending_removals(loaded: Lang3sTopicModel):
    loaded.reset()

    assert loaded._to_remove == []


@pytest.mark.anyio
async def test_ac2_reset_drops_the_pending_batch_and_counters(loaded: Lang3sTopicModel):
    loaded.reset()

    assert loaded._batch == []
    assert loaded._batch_ids == []
    assert loaded._batch_keyphrases == {}
    assert loaded._batch_docs == 0
    assert loaded._merge_docs == 0
    assert loaded._next_doc_id == 0


@pytest.mark.anyio
async def test_ac2_reset_replaces_the_reducer_with_a_fresh_unfitted_one(loaded: Lang3sTopicModel):
    old = loaded._reducer

    loaded.reset()

    assert loaded._reducer is not old
    assert isinstance(loaded._reducer, OnlineReducer)
    assert loaded._reducer.fitted is False
    assert loaded._reducer.pca.n_components == REDUCED
    # The fresh reducer has learned nothing, so it cannot transform yet.
    with pytest.raises(RuntimeError):
        loaded._reducer.transform(_full(0).reshape(1, -1))


@pytest.mark.anyio
async def test_ac2_reset_does_not_load_the_reducer_file_still_on_disk(
    monkeypatch: pytest.MonkeyPatch, loaded: Lang3sTopicModel, reducer_file: Path
):
    assert reducer_file.exists()
    loads: list[Any] = []
    real_load = OnlineReducer.load

    def spy(model_file, throw_on_error: bool = True):
        loads.append(model_file)
        return real_load(model_file, throw_on_error=throw_on_error)

    monkeypatch.setattr(OnlineReducer, "load", staticmethod(spy))

    loaded.reset()

    assert loads == [], "reset must not read topic_reducer.npz"
    assert loaded._reducer.fitted is False


@pytest.mark.anyio
async def test_ac2_reset_does_not_read_stored_topics_again(loaded: Lang3sTopicModel):
    # reset takes no reader: the model never goes back to the database for the deleted topics.
    loaded.reset()

    assert len(loaded) == 0


def test_ac2_reset_on_a_fresh_model_leaves_it_empty_and_unfitted(reducer_file: Path):
    reducer_file.unlink()
    model = Lang3sTopicModel()

    model.reset()

    assert len(model) == 0
    assert model._to_remove == []
    assert model._batch == []
    assert model._next_doc_id == 0
    assert model._reducer.fitted is False


@pytest.mark.anyio
async def test_ac2_reset_twice_is_harmless(loaded: Lang3sTopicModel):
    loaded.reset()
    loaded.reset()

    assert len(loaded) == 0
    assert loaded._reducer.fitted is False


@pytest.mark.anyio
async def test_ac2_flush_right_after_a_reset_learns_nothing(loaded: Lang3sTopicModel):
    # The batch pending before the reset must not be fitted by the next finalize.
    loaded.reset()

    loaded.flush()

    assert len(loaded) == 0
    assert loaded._to_remove == []


# ====================================================================================================================
# AC3: after a reset, the next write passes only topics learned after the reset, and no pre-reset topic or removal
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac3_write_right_after_a_reset_passes_no_pre_reset_topic_or_removal(
    monkeypatch: pytest.MonkeyPatch, loaded: Lang3sTopicModel
):
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock())
    writer = _RecordingWriter()

    loaded.reset()
    await loaded.write_topics(writer, search=_search_mock())

    (call,) = writer.calls
    assert call["to_update"] == []
    assert call["to_remove"] == []
    assert len(loaded) == 0


@pytest.mark.anyio
async def test_ac3_topics_learned_after_a_reset_are_written_without_any_pre_reset_topic(
    monkeypatch: pytest.MonkeyPatch, loaded: Lang3sTopicModel
):
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock())
    writer = _RecordingWriter()

    loaded.reset()
    _new_documents(loaded)
    loaded.flush()
    await loaded.write_topics(writer, search=_search_mock())

    (call,) = writer.calls
    written: list[TopicInfo] = call["to_update"]
    assert written, "topics learned from the post-reset documents must be written"
    assert call["to_remove"] == [], "no pre-reset topic may be passed for removal"
    for topic in written:
        assert topic.is_existing is False, f"topic {topic.id} ({topic.name}) is a pre-reset topic"
        assert topic.id not in PRE_RESET_IDS
        assert topic.name not in PRE_RESET_NAMES
    # Two clusters were added, the first at the old "economy" direction: it is a new topic, not the old one.
    assert len(written) == 2
    assert sum(t.sentence_count for t in written) >= 2
    # The reducer was refitted on the post-reset data only.
    assert loaded._reducer.fitted is True


@pytest.mark.anyio
async def test_ac3_post_reset_document_ids_restart_from_zero(loaded: Lang3sTopicModel):
    loaded.reset()
    loaded.partial_fit_document_sentences([_full(4)])

    assert loaded._batch_ids == [0]
    assert loaded._next_doc_id == 1


@pytest.mark.anyio
async def test_ac3_without_a_reset_the_old_topic_absorbs_the_new_data(
    monkeypatch: pytest.MonkeyPatch, loaded: Lang3sTopicModel
):
    """Control for the test above: without reset, the post-reset data would be written into the old "economy" topic
    and the queued removal would still be passed, so that test checks what reset changes."""
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock())
    writer = _RecordingWriter()

    _new_documents(loaded)
    loaded.flush()
    await loaded.write_topics(writer, search=_search_mock())

    (call,) = writer.calls
    # Claim 1: the post-reset "budget" cluster (axis 0) is absorbed into the stored "economy" topic, which is written.
    economy = [t for t in call["to_update"] if t.id == 7]
    assert len(economy) == 1, [(t.id, t.name, t.is_existing) for t in call["to_update"]]
    assert economy[0].is_existing is True
    assert economy[0].name == "economy"
    # Claim 2: the removal queued before the new data is still passed to the writer.
    assert [t.id for t in call["to_remove"]] == [99]
    assert call["to_remove"][0].name == "queued-for-removal"


# ====================================================================================================================
# Review fix T1: a fixed topic is dropped by reset too, and never written afterwards
# ====================================================================================================================

FIXED_ID = 3
FIXED_NAME = "fixed-weather"


@pytest.fixture
async def loaded_with_fixed(reducer_file: Path) -> Lang3sTopicModel:
    """A model that loaded a fixed topic (on axis 5, where a post-reset cluster will land) and a normal one."""
    model = Lang3sTopicModel()
    fixed = Topic(id=FIXED_ID, name=FIXED_NAME, is_fixed=True, embedding=_full(5), sentence_count=20, document_count=6)
    await model.read_topics(reader=_reader([fixed, _stored(7, "economy", _full(0))]))
    assert any(t.is_fixed for t in model._topics), "the fixture expects a fixed topic to be loaded"
    return model


@pytest.mark.anyio
async def test_t1_reset_drops_a_fixed_topic(loaded_with_fixed: Lang3sTopicModel):
    loaded_with_fixed.reset()

    assert len(loaded_with_fixed) == 0
    assert FIXED_ID not in loaded_with_fixed._topics
    assert not any(t.is_fixed for t in loaded_with_fixed._topics)


@pytest.mark.anyio
async def test_t1_write_right_after_a_reset_sends_no_pre_reset_fixed_topic(
    monkeypatch: pytest.MonkeyPatch, loaded_with_fixed: Lang3sTopicModel
):
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock())
    writer = _RecordingWriter()

    loaded_with_fixed.reset()
    # Fixed topics skip the support pruning, so without reset this one would always be written.
    await loaded_with_fixed.write_topics(writer, search=_search_mock(sentences=0, documents=0))

    (call,) = writer.calls
    assert call["to_update"] == []
    assert call["to_remove"] == []


@pytest.mark.anyio
async def test_t1_topics_learned_after_a_reset_include_no_pre_reset_fixed_topic(
    monkeypatch: pytest.MonkeyPatch, loaded_with_fixed: Lang3sTopicModel
):
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock())
    writer = _RecordingWriter()

    loaded_with_fixed.reset()
    _new_documents(loaded_with_fixed)
    loaded_with_fixed.flush()
    await loaded_with_fixed.write_topics(writer, search=_search_mock())

    (call,) = writer.calls
    written: list[TopicInfo] = call["to_update"]
    assert len(written) == 2
    assert call["to_remove"] == []
    for topic in written:
        assert topic.is_fixed is False, f"topic {topic.id} ({topic.name}) is the pre-reset fixed topic"
        assert topic.is_existing is False
        assert topic.id != FIXED_ID
        assert topic.name != FIXED_NAME


@pytest.mark.anyio
async def test_t1_without_a_reset_the_fixed_topic_is_written(
    monkeypatch: pytest.MonkeyPatch, loaded_with_fixed: Lang3sTopicModel
):
    """Control for the T1 tests: without reset, the fixed topic is written even with no support."""
    monkeypatch.setattr(model_module, "generate_topic_names", AsyncMock())
    writer = _RecordingWriter()

    await loaded_with_fixed.write_topics(writer, search=_search_mock(sentences=0, documents=0))

    (call,) = writer.calls
    fixed = [t for t in call["to_update"] if t.id == FIXED_ID]
    assert len(fixed) == 1
    assert fixed[0].is_fixed is True
