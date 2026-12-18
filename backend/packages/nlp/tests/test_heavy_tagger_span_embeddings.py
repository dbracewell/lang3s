"""Story 114 review fix: heavy-tagger span annotations carry the mean embedding of their tokens.

``HeavyTagger.tag`` turns token-level task outputs into span ``TextAnnotation``s (for example ``phrase_chunk`` spans
with value ``NP``). Those spans are created after token embeddings exist, so each one must carry the mean of its tokens'
embeddings instead of the default zero vector. The multitask transformer is faked like in
``test_annotation_source_version.py``; ``HeavyTagger`` is built without ``__init__`` so no model is loaded.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from lang3s.core import config
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

DIM = config.semantic_embedding_dimension

SENTENCES = [
    ["Apple", "sued", "the", "Korean", "rival", "."],
    ["The", "tech", "giant", "won", "."],
]


def _embedding(i: int) -> np.ndarray:
    vec = np.zeros(DIM, dtype=np.float32)
    vec[i] = 1.0
    vec[DIM - 1 - i] = 0.5 + i
    return vec


def _doc() -> Document:
    flat = [w for sent in SENTENCES for w in sent]
    doc = Document.create_text_document(
        document_id="heavy-tagger-spans",
        document_title="Heavy tagger spans",
        text_content=" ".join(flat),
        document_metadata={"language": "en"},
    )
    offset = 0
    for s_idx, words in enumerate(SENTENCES):
        doc.text.add_annotation(
            content=" ".join(words),
            start=offset,
            end=offset + len(words),
            sentence_index=s_idx,
            type_=AnnotationTypes.SENTENCE,
            value="sentence",
            source="core",
            metadata_json={Metadata.WEIGHT.value: 1},
        )
        for word in words:
            doc.text.add_annotation(
                content=word,
                start=offset,
                end=offset + 1,
                sentence_index=s_idx,
                type_=AnnotationTypes.TOKEN,
                value="NOUN",
                source="core",
                embedding=_embedding(offset),
            )
            offset += 1
    return doc


def _tag(monkeypatch: pytest.MonkeyPatch, doc: Document, labels: list[list[tuple[str, int, int]]]) -> None:
    from lang3s.nlp.pipeline.heavy_tagger import tagger as tagger_module
    from lang3s.nlp.pipeline.heavy_tagger.typedefs import TaskType

    class FakeTransformer:
        def forward(self, embeddings: Any, language: Any = None, tasks: Any = None) -> dict[str, Any]:
            return {
                "phrase_chunks": SimpleNamespace(
                    annotation_type=AnnotationTypes.PHRASE_CHUNK.value,
                    task_type=TaskType.TOKEN,
                    labels=labels,
                )
            }

    monkeypatch.setattr(tagger_module, "MultiTaskTransformer", FakeTransformer)
    tagger = object.__new__(tagger_module.HeavyTagger)
    tagger.transformer = FakeTransformer()  # type: ignore[assignment]
    tagger.tag(doc, embeddings=SimpleNamespace(), tasks=None)  # type: ignore[arg-type]


def _mean_token_embedding(doc: Document, start: int, end: int) -> np.ndarray:
    return np.mean([t.embedding for t in doc.text.tokens[start:end]], axis=0)


def test_heavy_tagger_np_phrase_chunk_gets_the_mean_of_its_token_embeddings(monkeypatch: pytest.MonkeyPatch):
    doc = _doc()

    # Sentence-local offsets: "the Korean rival" (2, 5) in sentence 0, "The tech giant" (0, 3) in sentence 1.
    _tag(monkeypatch, doc, [[("NP", 2, 5)], [("NP", 0, 3)]])

    chunks = sorted(doc.text.annotations_of_type(AnnotationTypes.PHRASE_CHUNK), key=lambda a: a.start)
    assert [(c.start, c.end, c.value) for c in chunks] == [(2, 5, "NP"), (6, 9, "NP")]
    for chunk in chunks:
        assert np.any(chunk.embedding), f"phrase chunk {chunk.content!r} has a zero embedding"
        np.testing.assert_allclose(
            chunk.embedding, _mean_token_embedding(doc, chunk.start, chunk.end), rtol=1e-5, atol=1e-6
        )


def test_heavy_tagger_single_token_span_gets_that_tokens_embedding(monkeypatch: pytest.MonkeyPatch):
    doc = _doc()

    _tag(monkeypatch, doc, [[("NP", 0, 1)], []])

    (chunk,) = doc.text.annotations_of_type(AnnotationTypes.PHRASE_CHUNK)
    assert chunk.content == "Apple"
    np.testing.assert_allclose(chunk.embedding, doc.text.tokens[0].embedding, rtol=1e-6)
