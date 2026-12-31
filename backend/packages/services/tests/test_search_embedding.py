"""Story 204-sentence-search-api: embedding a search query without blocking the API (criteria 7 and 8).

``Embedder`` is replaced by a fake that is a singleton like the real one, so no model is loaded.
"""

import asyncio
import threading
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from lang3s.core.extra.typing import SingletonMeta
from lang3s.services.common.exceptions import ServiceUnavailableException
from lang3s.services.domain.search.embedding import embed_query


class _Model:
    """What the fake embedder does while it loads and runs, and what it saw."""

    def __init__(self) -> None:
        self.loads = 0
        self.active = 0
        self.most_active = 0
        self.hooks: dict[str, Callable[[], None]] = {}
        self._lock = threading.Lock()

    def enter(self, stage: str) -> None:
        with self._lock:
            self.loads += stage == "load"
            self.active += 1
            self.most_active = max(self.most_active, self.active)
        try:
            self.hooks.get(stage, lambda: None)()
        finally:
            with self._lock:
                self.active -= 1


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> _Model:
    model = _Model()

    class FakeEmbedder(metaclass=SingletonMeta):
        def __init__(self) -> None:
            model.enter("load")

        def __call__(self, texts: list[str], **_: Any) -> SimpleNamespace:
            assert isinstance(texts, list)
            model.enter("run")
            vectors = [np.array([len(text), 0.5], dtype=np.float32) for text in texts]
            return SimpleNamespace(sentence_embeddings=vectors)

    monkeypatch.setattr("lang3s.nlp.embedding.Embedder", FakeEmbedder)
    return model


def test_returns_the_sentence_embedding_as_plain_floats(model: _Model):
    embedding = asyncio.run(embed_query("tax"))

    assert embedding == [3.0, 0.5]
    # asyncpg and pgvector do not accept every numpy scalar.
    assert [type(value) for value in embedding] == [float, float]


@pytest.mark.parametrize("stage", ["load", "run"])
def test_event_loop_keeps_running_while_the_model_is_busy(model: _Model, stage: str):
    started, release = threading.Event(), threading.Event()
    released_in_time: list[bool] = []

    def block() -> None:
        started.set()
        # Only the event loop sets ``release``, so this times out if the model runs on the event loop.
        released_in_time.append(release.wait(timeout=5))

    model.hooks[stage] = block

    async def search_and_do_other_work() -> list[float]:
        search = asyncio.create_task(embed_query("tax"))
        async with asyncio.timeout(10):
            while not started.is_set():
                await asyncio.sleep(0.001)
            release.set()
            return await search

    assert asyncio.run(search_and_do_other_work()) == [3.0, 0.5]
    assert released_in_time == [True]


def test_simultaneous_searches_load_the_model_once_and_take_turns(model: _Model):
    model.hooks = {"load": lambda: time.sleep(0.02), "run": lambda: time.sleep(0.02)}
    texts = ["x" * length for length in range(1, 7)]

    async def search_all() -> list[list[float]]:
        return await asyncio.gather(*(embed_query(text) for text in texts))

    assert asyncio.run(search_all()) == [[float(len(text)), 0.5] for text in texts]
    assert model.loads == 1
    assert model.most_active == 1


@pytest.mark.parametrize("stage", ["load", "run"])
def test_model_failure_is_a_generic_503_and_the_next_search_tries_again(model: _Model, stage: str):
    def fail() -> None:
        raise OSError("/srv/models/embedding has no nli_compressed.pt")

    model.hooks[stage] = fail
    for _ in range(2):
        with pytest.raises(ServiceUnavailableException) as raised:
            asyncio.run(embed_query("tax"))
        assert raised.value.code == 503
        assert "nli_compressed" not in f"{raised.value} {raised.value.reason}"
        assert "/srv" not in f"{raised.value} {raised.value.reason}"

    model.hooks.clear()
    assert asyncio.run(embed_query("tax")) == [3.0, 0.5]
