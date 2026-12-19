"""Story 139 (AC1, AC4): the steps that run before coref are defined once in ``lang3s.nlp``.

Interface under test (approved design):

- ``lang3s.nlp.pipeline.core.pre_coref_steps() -> list[PipelineStep]`` returns ``[heavy_tagger_step,
  ner_pipeline_step]`` (the objects from ``lang3s.nlp.pipeline.heavy_tagger`` and ``lang3s.nlp.pipeline.ner``), in
  that order. It is the single definition.
- ``lang3s.nlp.pipeline.core.annotate_parsed(docs, steps, *, embed=_embed_documents) -> None`` embeds documents that
  are already parsed and runs each step, in order, on ``PipelineDocument`` wrappers of those same documents, without
  calling spaCy (``core_nlp``) again. ``embed`` takes the list of documents and returns one ``EmbeddingResult`` each.
- ``build_pipeline``'s processor is ``core_nlp`` followed by ``annotate_parsed`` (called through the module-level name
  ``lang3s.nlp.pipeline.core.annotate_parsed``); its behavior is unchanged (tasks still reach the steps, spaCy runs
  once per batch).
- ``lang3s.nlp.main._get_default_pipeline()`` builds with ``pre_coref_steps()`` (looked up through the module-level
  name ``lang3s.nlp.main.pre_coref_steps``) followed by ``coref_pipeline_step``, ``event_extraction_step`` and
  ``keyphrase_extraction_step``.

Documents are parsed with the installed ``en_core_web_sm``. Embeddings are fakes; the heavy tagger, NER and coref
models never load. Importing ``lang3s.nlp.main`` imports torch, spaCy and GLiNER but loads no model weights.
"""

from __future__ import annotations

from collections.abc import Iterable
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

import lang3s.nlp.pipeline.core as core
from lang3s.core.schema import File
from lang3s.nlp.embedding import EmbeddingResult, SentenceTokenMapping
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.pipeline.typedefs import PipelineDocument
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

DIM = 8
TEXTS = (
    "Apple said it would open a store in Paris. Tim Cook announced the plan on Monday.",
    "Mary met John. She told him about the city.",
)


def _parsed(text: str, document_id: str) -> Document:
    doc = Document.create_text_document(
        document_id=document_id,
        document_title=document_id,
        text_content=text,
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
    return doc


def _token_layout(doc: Document) -> list[tuple[str, Any, Any, int]]:
    return [
        (t.content, t.get(Metadata.START_CHAR), t.get(Metadata.END_CHAR), t.sentence_index) for t in doc.text.tokens
    ]


def _empty_result() -> EmbeddingResult:
    return EmbeddingResult(word_embeddings=[], sentence_embeddings=[], token_embeddings=[], mapping=[])


class FakeEmbed:
    """Stands in for ``_embed_documents``: records each call and returns one distinct result per document."""

    def __init__(self) -> None:
        self.calls: list[list[Document]] = []
        self.results: list[EmbeddingResult] = []

    def __call__(self, docs: list[Document]) -> list[EmbeddingResult]:
        self.calls.append(list(docs))
        results = [_empty_result() for _ in docs]
        self.results.extend(results)
        return results


class RecordingStep:
    """A pipeline step that records what it saw, appends its name to a shared log, and adds one entity annotation."""

    def __init__(self, name: str, log: list[str]) -> None:
        self.name = name
        self.log = log
        self.calls: list[tuple[list[PipelineDocument], Any]] = []

    def __call__(self, docs: list[PipelineDocument], tasks: Iterable[str] | None = None) -> None:
        self.log.append(self.name)
        self.calls.append((list(docs), tasks))
        for pdoc in docs:
            token = pdoc.document.text.tokens[0]
            pdoc.document.text.add_annotation(
                start=0,
                end=1,
                type_=AnnotationTypes.ENTITY,
                value="ORG",
                content=token.content,
                source=self.name,
                sentence_index=token.sentence_index,
            )


def _explode(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("annotate_parsed must not run spaCy (core_nlp) on already-parsed documents")


# ====================================================================================================================
# AC1: pre_coref_steps is the single definition
# ====================================================================================================================


def test_ac1_pre_coref_steps_are_the_heavy_tagger_then_ner():
    from lang3s.nlp.pipeline.heavy_tagger import heavy_tagger_step
    from lang3s.nlp.pipeline.ner import ner_pipeline_step

    steps = core.pre_coref_steps()

    assert len(steps) == 2
    assert steps[0] is heavy_tagger_step
    assert steps[1] is ner_pipeline_step


def test_ac1_pre_coref_steps_returns_a_fresh_list_each_call():
    first = core.pre_coref_steps()
    first.append(_explode)
    first.reverse()

    second = core.pre_coref_steps()

    assert len(second) == 2
    assert _explode not in second


def test_ac1_main_default_pipeline_uses_pre_coref_steps_then_coref_event_keyphrase(monkeypatch: pytest.MonkeyPatch):
    import lang3s.nlp.main as nlp_main
    from lang3s.nlp.pipeline.coref.pipeline_step import coref_pipeline_step
    from lang3s.nlp.pipeline.event import event_extraction_step
    from lang3s.nlp.pipeline.keyword import keyphrase_extraction_step

    sentinel_a = RecordingStep("sentinel-a", [])
    sentinel_b = RecordingStep("sentinel-b", [])
    pre_calls: list[int] = []

    def fake_pre_coref_steps() -> list[Any]:
        pre_calls.append(1)
        return [sentinel_a, sentinel_b]

    captured: list[list[Any]] = []
    built = object()

    def fake_build(*args: Any, **kwargs: Any) -> object:
        steps = kwargs["steps"] if "steps" in kwargs else args[0]
        captured.append(list(steps))
        return built

    monkeypatch.setattr(nlp_main, "pre_coref_steps", fake_pre_coref_steps, raising=False)
    monkeypatch.setattr(nlp_main, "build_pipeline", fake_build)
    monkeypatch.setattr(nlp_main, "_default_pipeline", None)

    assert nlp_main._get_default_pipeline() is built  # pyright: ignore[reportPrivateUsage]

    assert pre_calls, "lang3s.nlp.main did not take its pre-coref steps from pre_coref_steps()"
    assert len(captured) == 1
    expected = [sentinel_a, sentinel_b, coref_pipeline_step, event_extraction_step, keyphrase_extraction_step]
    assert len(captured[0]) == len(expected), captured[0]
    assert all(got is want for got, want in zip(captured[0], expected, strict=True)), captured[0]


# ====================================================================================================================
# AC4: annotate_parsed embeds and runs the steps without re-parsing, keeping every token boundary
# ====================================================================================================================


@pytest.fixture
def parsed_docs() -> list[Document]:
    return [_parsed(text, f"doc-{k}") for k, text in enumerate(TEXTS)]


@pytest.fixture
def no_spacy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(core, "core_nlp", _explode)
    monkeypatch.setattr("lang3s.nlp.pipeline.spacy.core_nlp", _explode)


def test_ac4_annotate_parsed_runs_the_steps_in_order_on_wrappers_of_the_same_documents(
    parsed_docs: list[Document], no_spacy: None
):
    log: list[str] = []
    first, second = RecordingStep("first", log), RecordingStep("second", log)
    embed = FakeEmbed()

    result = core.annotate_parsed(parsed_docs, [first, second], embed=embed)

    assert result is None
    assert log == ["first", "second"]
    for step in (first, second):
        assert len(step.calls) == 1
        wrapped, tasks = step.calls[0]
        assert tasks is None
        assert all(isinstance(pdoc, PipelineDocument) for pdoc in wrapped)
        assert [id(pdoc.document) for pdoc in wrapped] == [id(doc) for doc in parsed_docs]
        assert [id(pdoc.embedding) for pdoc in wrapped] == [id(r) for r in embed.results]


def test_ac4_annotate_parsed_embeds_every_document_once_in_one_call(parsed_docs: list[Document], no_spacy: None):
    embed = FakeEmbed()

    core.annotate_parsed(parsed_docs, [RecordingStep("only", [])], embed=embed)

    assert len(embed.calls) == 1
    assert [id(doc) for doc in embed.calls[0]] == [id(doc) for doc in parsed_docs]


def test_ac4_annotate_parsed_keeps_tokens_sentences_and_offsets(parsed_docs: list[Document], no_spacy: None):
    before = [_token_layout(doc) for doc in parsed_docs]
    sentences_before = [len(doc.text.sentences) for doc in parsed_docs]

    core.annotate_parsed(parsed_docs, [RecordingStep("a", []), RecordingStep("b", [])], embed=FakeEmbed())

    assert [_token_layout(doc) for doc in parsed_docs] == before
    assert [len(doc.text.sentences) for doc in parsed_docs] == sentences_before
    # The steps did annotate the documents in place.
    assert all(
        any(a.type_ == AnnotationTypes.ENTITY and a.source in ("a", "b") for a in doc.text.annotations)
        for doc in parsed_docs
    )


def test_ac4_annotate_parsed_with_no_steps_only_embeds(parsed_docs: list[Document], no_spacy: None):
    before = [_token_layout(doc) for doc in parsed_docs]
    embed = FakeEmbed()

    core.annotate_parsed(parsed_docs, [], embed=embed)

    assert len(embed.calls) == 1
    assert [_token_layout(doc) for doc in parsed_docs] == before


def test_ac4_annotate_parsed_propagates_a_failing_step(parsed_docs: list[Document], no_spacy: None):
    log: list[str] = []

    def broken(docs: list[PipelineDocument], tasks: Iterable[str] | None = None) -> None:
        raise RuntimeError("step failed")

    after = RecordingStep("after", log)

    with pytest.raises(RuntimeError, match="step failed"):
        core.annotate_parsed(parsed_docs, [broken, after], embed=FakeEmbed())
    assert log == []


# ====================================================================================================================
# AC1/AC4: build_pipeline's processor is core_nlp followed by annotate_parsed, behavior unchanged
# ====================================================================================================================


class FakeEmbedder:
    """Deterministic ``Embedder`` stand-in for ``_embed_documents``; never loads a transformer."""

    def __init__(self) -> None:
        self.model = SimpleNamespace(eval=lambda: None)

    def __call__(self, sentences: list[list[str]], is_split_into_words: bool = True, **_: Any) -> EmbeddingResult:
        words = [np.ones((len(s), DIM), dtype=np.float32) for s in sentences]
        return EmbeddingResult(
            word_embeddings=words,
            sentence_embeddings=[np.ones(DIM, dtype=np.float32) for _ in sentences],
            token_embeddings=words,
            mapping=[SentenceTokenMapping(token_count=len(s), word_ids=list(range(len(s)))) for s in sentences],
        )


def test_ac1_build_pipeline_parses_once_then_delegates_to_annotate_parsed(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(core, "Embedder", FakeEmbedder)
    real_core_nlp = core.core_nlp
    parses: list[list[str]] = []

    def counting_core_nlp(lang: str, docs: list[Document]) -> Any:
        parses.append([doc.id for doc in docs])
        return real_core_nlp(lang, docs)

    monkeypatch.setattr(core, "core_nlp", counting_core_nlp)

    real_annotate_parsed = getattr(core, "annotate_parsed", None)
    assert real_annotate_parsed is not None, "lang3s.nlp.pipeline.core.annotate_parsed is missing"

    delegated: list[tuple[list[str], list[Any]]] = []

    def spy_annotate_parsed(docs: Any, steps: Any, *args: Any, **kwargs: Any) -> Any:
        delegated.append(([doc.id for doc in docs], list(steps)))
        assert [doc_ids for doc_ids in parses] == [[doc.id for doc in docs]], "spaCy must run before annotate_parsed"
        return real_annotate_parsed(docs, steps, *args, **kwargs)

    monkeypatch.setattr(core, "annotate_parsed", spy_annotate_parsed)

    log: list[str] = []
    step = RecordingStep("step", log)
    pipeline = core.build_pipeline(steps=[step])
    files = [
        File(content=TEXTS[0], doc_id="f-0", metadata={"language": "en"}),
        File(content=TEXTS[1], doc_id="f-1", metadata={"language": "en"}),
    ]

    docs = [doc for batch in pipeline(files, tasks=["ner"], batch_size=2, max_workers=1) for doc in batch]

    assert [doc.id for doc in docs] == ["f-0", "f-1"]
    assert parses == [["f-0", "f-1"]], "spaCy must run exactly once per language batch"
    assert len(delegated) == 1
    assert delegated[0][0] == ["f-0", "f-1"]
    assert delegated[0][1] == [step]
    # Behavior unchanged: the step still receives the requested tasks.
    assert len(step.calls) == 1
    assert list(step.calls[0][1]) == ["ner"]


def test_ac4_annotate_parsed_rejects_an_embed_with_fewer_results_than_documents_and_runs_no_step(
    parsed_docs: list[Document], no_spacy: None
):
    """A short embedding result must not silently drop documents: ``zip(..., strict=True)`` raises ``ValueError``."""
    log: list[str] = []
    step = RecordingStep("step", log)

    def short_embed(docs: list[Document]) -> list[EmbeddingResult]:
        return [_empty_result() for _ in docs[:-1]]

    with pytest.raises(ValueError):
        core.annotate_parsed(parsed_docs, [step], embed=short_embed)
    assert log == []
    assert step.calls == []
