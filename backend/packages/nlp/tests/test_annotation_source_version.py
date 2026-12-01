"""Story 060-annotation-source-model-version: annotations record the model version that produced them.

Interface under test (agreed design):

- ``lang3s.nlp.schema.format_source(component, version) -> str`` returns ``f"{component}@{version}"`` and raises
  ``ValueError`` when ``component`` is empty or contains ``@``, or when ``version`` contains ``@``, so the result always
  has exactly one ``@``. ``lang3s.nlp.schema.source_component(source) -> str`` returns the part before the first ``@``;
  a legacy value without ``@`` (``"ner"``) is returned unchanged. Both are exported from ``lang3s.nlp.schema``.
- ``lang3s.nlp.pipeline.versioning.package_version() -> str`` returns the installed ``lang3s-nlp`` version.
- core (spaCy): ``core@{meta['lang']}_{meta['name']}-{meta['version']}`` of the loaded pipeline, built by
  ``lang3s.nlp.pipeline.spacy.core_source(nlp)``; ``core_nlp`` stamps it on every annotation it creates.
- ner (GLiNER): ``ner@{config.ner_model}``.
- event, coref and heavy tagger (no model metadata): ``<component>@<package_version()>``, where the heavy tagger's
  component is its task name.
- ``Text.remove_annotations(sources=[...])`` matches on the component, so ``["ner"]`` removes ``ner@...`` and legacy
  ``ner`` annotations only.

Model metadata is faked: a blank spaCy pipeline with overridden ``meta``, a fake GLiNER class, and a fake multitask
transformer. The Hobbs coref test reuses the installed ``en_core_web_sm`` parse like ``test_hobbs_coref.py``. No model
is downloaded and no GPU is used.
"""

from __future__ import annotations

import importlib
import importlib.metadata
from types import SimpleNamespace
from typing import Any

import pytest
import spacy

from lang3s.core import config
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

FAKE_SPACY_META = {"lang": "en", "name": "core_web_trf", "version": "3.8.0"}
FAKE_CORE_SOURCE = "core@en_core_web_trf-3.8.0"
FAKE_NER_MODEL = "acme/gliner-fake-v9.9"


def _schema() -> Any:
    return importlib.import_module("lang3s.nlp.schema")


def _installed_version() -> str:
    return importlib.metadata.version("lang3s-nlp")


def _assert_one_at(sources: set[str]) -> None:
    for source in sources:
        assert source.count("@") == 1, f"source {source!r} does not have exactly one '@'"


# --------------------------------------------------------------------------------------------------------------------
# Document builders (hand-parsed; no model)
# --------------------------------------------------------------------------------------------------------------------
# (word, lemma, pos, dep, head index)
Word = tuple[str, str, str, str, int]

ATTACKED_BY_SENATOR: list[Word] = [
    ("The", "the", "DET", "det", 1),
    ("city", "city", "NOUN", "nsubjpass", 3),
    ("was", "be", "AUX", "auxpass", 3),
    ("attacked", "attack", "VERB", "ROOT", 3),
    ("by", "by", "ADP", "agent", 3),
    ("the", "the", "DET", "det", 6),
    ("senator", "senator", "NOUN", "pobj", 4),
]


def _hand_parsed_doc(words: list[Word], source: str = "test") -> Document:
    """A single-sentence document whose tokens carry lemma, dependency and char offsets."""
    content = " ".join(w[0] for w in words)
    doc = Document.create_text_document(
        document_id="doc-060",
        document_title="Source versions",
        text_content=content,
        document_metadata={"language": "en"},
    )
    doc.text.add_annotation(
        content=content,
        start=0,
        end=len(words),
        sentence_index=0,
        type_=AnnotationTypes.SENTENCE,
        value="sentence",
        source=source,
    )
    cursor = 0
    for index, (word, lemma, pos, dep, head) in enumerate(words):
        start_char = content.index(word, cursor)
        end_char = start_char + len(word)
        cursor = end_char
        doc.text.add_annotation(
            content=word,
            start=index,
            end=index + 1,
            sentence_index=0,
            type_=AnnotationTypes.TOKEN,
            value=pos,
            source=source,
            metadata_json={
                Metadata.LEMMA: lemma,
                Metadata.RELATION: dep,
                Metadata.HEAD: head,
                Metadata.START_CHAR: start_char,
                Metadata.END_CHAR: end_char,
            },
        )
    return doc


# ====================================================================================================================
# AC1: format_source / source_component helpers exported from lang3s.nlp.schema
# ====================================================================================================================
def test_ac1_schema_exports_format_source_and_source_component():
    schema = _schema()
    assert "format_source" in schema.__all__
    assert "source_component" in schema.__all__
    assert callable(schema.format_source)
    assert callable(schema.source_component)


@pytest.mark.parametrize(
    ("component", "version", "expected"),
    [
        ("core", "en_core_web_trf-3.8.0", "core@en_core_web_trf-3.8.0"),
        ("ner", "knowledgator/gliner-bi-base-v2.0", "ner@knowledgator/gliner-bi-base-v2.0"),
        ("event", "0.1.0", "event@0.1.0"),
        ("sentiment_task", "0.1.0", "sentiment_task@0.1.0"),
    ],
)
def test_ac1_format_source_joins_component_and_version_with_one_at(component: str, version: str, expected: str):
    result = _schema().format_source(component, version)
    assert result == expected
    assert result.count("@") == 1


@pytest.mark.parametrize(
    ("component", "version"),
    [
        ("ner@old", "1.0"),
        ("@", "1.0"),
        ("", "1.0"),
        ("ner", "model@v2"),
        ("ner", ""),
    ],
)
def test_ac1_format_source_rejects_values_that_would_not_have_exactly_one_at(component: str, version: str):
    with pytest.raises(ValueError):
        _schema().format_source(component, version)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("ner@knowledgator/gliner-bi-base-v2.0", "ner"),
        ("core@en_core_web_trf-3.8.0", "core"),
        ("event@0.1.0", "event"),
        ("ner", "ner"),
        ("coref", "coref"),
    ],
)
def test_ac2_source_component_returns_the_part_before_the_at(source: str, expected: str):
    assert _schema().source_component(source) == expected


def test_ac1_source_component_inverts_format_source():
    schema = _schema()
    assert schema.source_component(schema.format_source("ner", "knowledgator/gliner-bi-base-v2.0")) == "ner"


# ====================================================================================================================
# AC1 / AC5: package version fallback
# ====================================================================================================================
def test_ac5_package_version_is_the_installed_lang3s_nlp_version():
    versioning = importlib.import_module("lang3s.nlp.pipeline.versioning")
    version = versioning.package_version()
    assert version == _installed_version()
    assert version
    assert "@" not in version


# ====================================================================================================================
# AC1 / AC5: core (spaCy) source names the loaded pipeline and its version, from fake meta
# ====================================================================================================================
def _fake_spacy_pipeline() -> Any:
    """A blank multi-language pipeline (no model files) whose meta claims to be en_core_web_trf 3.8.0."""
    nlp = spacy.blank("xx")
    nlp.add_pipe("sentencizer")
    for key, value in FAKE_SPACY_META.items():
        nlp.meta[key] = value
    return nlp


def test_ac5_core_source_reads_lang_name_and_version_from_meta():
    from lang3s.nlp.pipeline.spacy import core_source

    fake = SimpleNamespace(meta={"lang": "en", "name": "core_web_trf", "version": "3.8.0"})
    assert core_source(fake) == FAKE_CORE_SOURCE


def test_ac5_core_source_of_another_model():
    from lang3s.nlp.pipeline.spacy import core_source

    fake = SimpleNamespace(meta={"lang": "es", "name": "core_news_sm", "version": "3.7.1"})
    assert core_source(fake) == "core@es_core_news_sm-3.7.1"


def test_ac5_core_source_of_a_blank_spacy_pipeline_with_fake_meta():
    from lang3s.nlp.pipeline.spacy import core_source

    assert core_source(_fake_spacy_pipeline()) == FAKE_CORE_SOURCE


def test_ac1_core_nlp_stamps_core_source_on_every_annotation(monkeypatch: pytest.MonkeyPatch):
    import lang3s.nlp.pipeline.spacy as spacy_module

    fake_nlp = _fake_spacy_pipeline()
    monkeypatch.setattr(spacy_module.CoreLanguageProcessor, "get_pipeline", lambda self, language: fake_nlp)
    doc = Document.create_text_document(
        document_id="core-060", document_title="Core", text_content="Alice met Bob. Then she left."
    )

    spacy_module.core_nlp("en", [doc])

    assert doc.text.tokens, "the fake pipeline should still produce tokens"
    assert doc.text.sentences, "the fake pipeline should still produce sentences"
    assert {a.source for a in doc.text.annotations} == {FAKE_CORE_SOURCE}


# ====================================================================================================================
# AC1 / AC5: ner (GLiNER) source names the configured model, with a fake GLiNER class
# ====================================================================================================================
class _FakeGLiNERModel:
    def encode_labels(self, labels: list[str], batch_size: int = 1) -> list[list[float]]:
        return [[0.0] for _ in labels]

    def batch_predict_with_embeds(self, chunks: list[str], *_a: Any, **_kw: Any) -> list[list[dict[str, Any]]]:
        results: list[list[dict[str, Any]]] = []
        for chunk in chunks:
            start = chunk.find("senator")
            results.append(
                [{"start": start, "end": start + len("senator"), "text": "senator", "label": "Person", "score": 0.9}]
                if start >= 0
                else []
            )
        return results


class _FakeGLiNER:
    requested: list[str] = []

    @classmethod
    def from_pretrained(cls, name: str, **_kw: Any) -> _FakeGLiNERModel:
        cls.requested.append(name)
        return _FakeGLiNERModel()


@pytest.fixture
def fake_ner(monkeypatch: pytest.MonkeyPatch) -> Any:
    import lang3s.nlp.pipeline.ner as ner_module

    def _prepare_labels(self: Any) -> None:
        self._labels = ["Person"]
        self._label_embeddings = self._ner_model.encode_labels(self._labels)

    _FakeGLiNER.requested = []
    monkeypatch.setattr(config, "ner_model", FAKE_NER_MODEL)
    monkeypatch.setattr(ner_module, "GLiNER", _FakeGLiNER)
    monkeypatch.setattr(ner_module.NamedEntityRecognition, "_prepare_labels", _prepare_labels)
    # Build a fresh instance instead of reusing (or leaking) the process-wide singleton.
    monkeypatch.setattr(ner_module.NamedEntityRecognition, "_instance", None)
    monkeypatch.setattr(ner_module, "_ner", None)
    return ner_module


def test_ac1_ner_annotations_name_the_configured_gliner_model(fake_ner: Any):
    doc = _hand_parsed_doc(ATTACKED_BY_SENATOR, source=FAKE_CORE_SOURCE)

    fake_ner.ner_pipeline_step([doc])

    assert _FakeGLiNER.requested and _FakeGLiNER.requested[0] == FAKE_NER_MODEL
    entities = doc.text.entities
    assert [e.content for e in entities] == ["senator"]
    assert entities[0].source == f"ner@{FAKE_NER_MODEL}"


def test_ac1_ner_source_follows_the_default_model_name_format(fake_ner: Any, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "ner_model", "knowledgator/gliner-bi-base-v2.0")
    doc = _hand_parsed_doc(ATTACKED_BY_SENATOR, source=FAKE_CORE_SOURCE)

    fake_ner.ner_pipeline_step([doc])

    assert {e.source for e in doc.text.entities} == {"ner@knowledgator/gliner-bi-base-v2.0"}


# ====================================================================================================================
# AC1 / AC5: event extraction has no model, so it falls back to the package version
# ====================================================================================================================
def test_ac5_event_annotations_use_the_package_version():
    from lang3s.nlp.pipeline.event import event_extraction_step

    doc = _hand_parsed_doc(ATTACKED_BY_SENATOR)
    before = {a.id for a in doc.text.annotations}

    event_extraction_step([SimpleNamespace(document=doc)])  # type: ignore[list-item]

    created = [a for a in doc.text.annotations if a.id not in before]
    assert any(a.type_ == AnnotationTypes.EVENT for a in created), "expected an event frame"
    assert any(a.type_ == AnnotationTypes.ENTITY for a in created), "expected an event argument span"
    assert {a.source for a in created} == {f"event@{_installed_version()}"}


def test_ac5_event_argument_spans_built_by_the_extractor_use_the_package_version():
    from lang3s.nlp.pipeline.event._extractor import EventExtractor

    doc = _hand_parsed_doc(ATTACKED_BY_SENATOR)
    city = doc.text.tokens[1]

    span = EventExtractor().get_clean_np_span(city)

    assert span.content == "The city"
    assert span.source == f"event@{_installed_version()}"


# ====================================================================================================================
# AC1 / AC5: coref (Hobbs) has no model metadata, so it falls back to the package version
# ====================================================================================================================
def test_ac5_coref_annotations_use_the_package_version(monkeypatch: pytest.MonkeyPatch):
    from lang3s.nlp.embedding import EmbeddingResult
    from lang3s.nlp.pipeline.coref import coref_pipeline_step
    from lang3s.nlp.pipeline.coref._indoc_coref import InDocumentCoref
    from lang3s.nlp.pipeline.spacy import core_nlp
    from lang3s.nlp.pipeline.typedefs import PipelineDocument

    in_memory_model = InDocumentCoref()
    monkeypatch.setattr(
        "lang3s.nlp.pipeline.coref._pipeline_step.get_in_document_coref_model",
        lambda: in_memory_model,
    )
    monkeypatch.setattr("lang3s.nlp.pipeline.coref._indoc_coref._coref", None)
    doc = Document.create_text_document(
        document_id="coref-060",
        document_title="Coref",
        text_content="John entered the room. He opened his laptop.",
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
    before = {a.id for a in doc.text.annotations}

    coref_pipeline_step(
        [
            PipelineDocument(
                doc,
                embedding=EmbeddingResult(mapping=[], sentence_embeddings=[], word_embeddings=[], token_embeddings=[]),
            )
        ]
    )

    created = [a for a in doc.text.annotations if a.id not in before]
    assert created, "expected Hobbs coref to add entity annotations"
    assert {a.source for a in created} == {f"coref@{_installed_version()}"}
    # Every annotation in the document, core and coref alike, has exactly one '@'.
    _assert_one_at({a.source for a in doc.text.annotations})


# ====================================================================================================================
# AC1 / AC5: heavy tagger span annotations use the task name and the package version
# ====================================================================================================================
def test_ac5_heavy_tagger_spans_use_the_task_name_and_package_version(monkeypatch: pytest.MonkeyPatch):
    from lang3s.nlp.pipeline.heavy_tagger import tagger as tagger_module
    from lang3s.nlp.pipeline.heavy_tagger.typedefs import TaskType

    class FakeTransformer:
        def forward(self, embeddings: Any, language: Any = None, tasks: Any = None) -> dict[str, Any]:
            return {
                "acme_roles": SimpleNamespace(
                    annotation_type="role",
                    task_type=TaskType.TOKEN,
                    labels=[[("AGENT", 5, 7)]],
                )
            }

    monkeypatch.setattr(tagger_module, "MultiTaskTransformer", FakeTransformer)
    doc = _hand_parsed_doc(ATTACKED_BY_SENATOR)
    tagger = object.__new__(tagger_module.HeavyTagger)
    tagger.transformer = FakeTransformer()  # type: ignore[assignment]

    tagger.tag(doc, embeddings=SimpleNamespace(), tasks=None)  # type: ignore[arg-type]

    roles = doc.text.annotations_of_type("role")
    assert [r.content for r in roles] == ["the senator"]
    assert roles[0].source == f"acme_roles@{_installed_version()}"


def test_ac1_heavy_tagger_sentence_metadata_source_stays_the_bare_task_name(monkeypatch: pytest.MonkeyPatch):
    """Sentence-level outputs are metadata, not annotations, so their ``source`` keeps the bare task name."""
    from lang3s.nlp.pipeline.heavy_tagger import tagger as tagger_module
    from lang3s.nlp.pipeline.heavy_tagger.typedefs import TaskType

    class FakeTransformer:
        def forward(self, embeddings: Any, language: Any = None, tasks: Any = None) -> dict[str, Any]:
            return {
                "acme_sentiment": SimpleNamespace(
                    annotation_type="sentiment",
                    task_type=TaskType.SENTENCE,
                    labels=[("negative", 0.75)],
                )
            }

    monkeypatch.setattr(tagger_module, "MultiTaskTransformer", FakeTransformer)
    doc = _hand_parsed_doc(ATTACKED_BY_SENATOR)
    before = {a.id for a in doc.text.annotations}
    tagger = object.__new__(tagger_module.HeavyTagger)
    tagger.transformer = FakeTransformer()  # type: ignore[assignment]

    tagger.tag(doc, embeddings=SimpleNamespace(), tasks=None)  # type: ignore[arg-type]

    sentence = doc.text.sentences[0]
    assert sentence["sentiment"] == {"value": "negative", "source": "acme_sentiment", "confidence": 0.75}
    assert "@" not in sentence["sentiment"]["source"]
    assert {a.id for a in doc.text.annotations} == before


# ====================================================================================================================
# AC2: purging by source matches on the component
# ====================================================================================================================
def _doc_with_sources(sources: list[str]) -> Document:
    words = [w[0] for w in ATTACKED_BY_SENATOR]
    doc = _hand_parsed_doc(ATTACKED_BY_SENATOR, source=FAKE_CORE_SOURCE)
    for i, source in enumerate(sources):
        doc.text.add_annotation(
            content=words[i],
            start=i,
            end=i + 1,
            sentence_index=0,
            type_=AnnotationTypes.ENTITY,
            value=f"V{i}",
            source=source,
        )
    return doc


def test_ac2_remove_annotations_by_component_removes_versioned_and_legacy_sources():
    doc = _doc_with_sources(["ner@knowledgator/gliner-bi-base-v2.0", "ner", "ner@acme/other-1.0", "event@0.1.0"])

    doc.text.remove_annotations(sources=["ner"])

    remaining_entities = {e.source for e in doc.text.entities}
    assert remaining_entities == {"event@0.1.0"}
    assert len(doc.text.tokens) == len(ATTACKED_BY_SENATOR)
    assert len(doc.text.sentences) == 1


def test_ac2_remove_annotations_does_not_match_a_component_that_only_shares_a_prefix():
    doc = _doc_with_sources(["ner@1.0", "nerd@1.0", "ner_extra@1.0"])

    doc.text.remove_annotations(sources=["ner"])

    assert sorted(e.source for e in doc.text.entities) == ["ner_extra@1.0", "nerd@1.0"]


def test_ac2_remove_annotations_keeps_other_components():
    doc = _doc_with_sources(["ner@m-1", "coref@0.1.0", "acme_roles@0.1.0"])

    doc.text.remove_annotations(sources=["coref", "acme_roles"])

    assert {e.source for e in doc.text.entities} == {"ner@m-1"}
    assert {t.source for t in doc.text.tokens} == {FAKE_CORE_SOURCE}


def test_ac2_remove_annotations_by_core_component_removes_versioned_core_tokens():
    doc = _doc_with_sources(["ner@m-1"])

    doc.text.remove_annotations(sources=["core"])

    assert doc.text.tokens == []
    assert {a.source for a in doc.text.annotations} == {"ner@m-1"}


def test_ac2_remove_annotations_by_type_is_unchanged():
    doc = _doc_with_sources(["ner@m-1", "event@0.1.0"])

    doc.text.remove_annotations(types=[AnnotationTypes.ENTITY])

    assert doc.text.entities == []
    assert len(doc.text.tokens) == len(ATTACKED_BY_SENATOR)


# ====================================================================================================================
# AC3: annotations stored with a legacy source keep it (no validation rejects or rewrites it)
# ====================================================================================================================
def test_ac3_legacy_source_without_version_is_still_accepted_and_unchanged():
    doc = _hand_parsed_doc(ATTACKED_BY_SENATOR, source="core")
    legacy = doc.text.add_annotation(
        content="senator", start=6, end=7, sentence_index=0, type_=AnnotationTypes.ENTITY, value="PER", source="ner"
    )

    assert legacy.source == "ner"
    assert {t.source for t in doc.text.tokens} == {"core"}
    assert doc.text.get_annotation_sources() == {"core", "ner"}
