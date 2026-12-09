from types import SimpleNamespace

import numpy as np
import pytest

import lang3s.nlp.pipeline.ner as ner_module
from lang3s.nlp.embedding import EmbeddingResult
from lang3s.nlp.ontology.core import OntologyEntry
from lang3s.nlp.pipeline.keyword import mmr_rank
from lang3s.nlp.pipeline.langdetect import detect_language
from lang3s.nlp.pipeline.ner import _is_valid_label, ner_pipeline_step
from lang3s.nlp.pipeline.typedefs import PipelineDocument
from lang3s.nlp.schema import AnnotationTypes, Document


def test_detect_language():
    assert detect_language("This is a simple English sentence.") == "en"
    assert detect_language("C'est une phrase en français.") == "fr"
    assert detect_language("Esta es una frase en español.") == "es"
    assert detect_language("Dies ist ein deutscher Satz.") == "de"


def test_mmr_rank():
    # 3 candidates:
    # candidate 0 matches doc closely
    # candidate 1 matches doc moderately
    # candidate 2 is orthogonal to doc
    doc_emb = np.array([[1.0, 0.0, 0.0]])
    cand_embs = np.array(
        [
            [0.9, 0.1, 0.0],
            [0.8, 0.2, 0.0],
            [0.0, 1.0, 0.0],
        ]
    )
    candidates = ["machine learning", "deep learning", "cooking recipes"]

    ranked = mmr_rank(
        doc_embedding=doc_emb,
        candidate_embeddings=cand_embs,
        candidates=candidates,
        top_n=2,
        diversity=0.5,
    )
    assert len(ranked) == 2
    # The first selected candidate should be the most relevant
    assert ranked[0][0] in ["machine learning", "deep learning"]


def test_ner_is_valid_label():
    child = OntologyEntry(id=2, name="Child", description="desc", path="ALL.Parent.Child")
    parent = OntologyEntry(id=1, name="Parent", description="desc", path="ALL.Parent", children=[child])
    # Parent has children, so is_leaf is False -> not a valid NER label
    assert parent.is_leaf is False
    assert _is_valid_label(parent) is False

    # Leaf without ml_tagged property defaults to True
    assert child.is_leaf is True
    assert _is_valid_label(child) is True

    # Leaf with ml_tagged=False
    from lang3s.nlp.ontology.core import OntologyProperty

    leaf_untagged = OntologyEntry(
        id=3,
        name="Leaf2",
        description="desc",
        path="ALL.Leaf2",
        properties={"ml_tagged": OntologyProperty(value=False, dataType="boolean")},
    )
    assert _is_valid_label(leaf_untagged) is False


def _make_tokenized_doc(doc_id: str, tokens: list[tuple[str, np.ndarray | None]], language: str = "en") -> Document:
    doc = Document.create_text_document(
        document_id=doc_id,
        document_title="NER Pronoun Test",
        text_content=" ".join(word for word, _ in tokens),
        document_metadata={"language": language},
    )
    assert doc.text is not None
    for idx, (word, emb) in enumerate(tokens):
        doc.text.add_annotation(
            content=word,
            type_=AnnotationTypes.TOKEN,
            value="WORD",
            start=idx,
            end=idx + 1,
            source="test",
            sentence_index=0,
            embedding=emb,
        )
    return doc


def test_ner_pipeline_step_tags_uncovered_person_pronouns_heuristically(monkeypatch: pytest.MonkeyPatch):
    emb_he = np.array([1.0, 2.0, 3.0], dtype=np.float32)
    emb_her = np.array([4.0, 5.0, 6.0], dtype=np.float32)
    doc = _make_tokenized_doc(
        "doc-pronouns",
        [("He", emb_he), ("met", None), ("her", emb_her), ("today", None)],
    )
    # Populate cache before calling ner_pipeline_step to verify clear_cache() refreshes entities.
    assert doc.text is not None
    assert doc.text.entities == []

    monkeypatch.setattr(ner_module, "get_ner_model", lambda: SimpleNamespace(process=lambda _docs: None))
    ner_pipeline_step([doc])  # type: ignore[list-item]

    entities = doc.text.entities
    assert [(e.content, e.value, e.source, e.start, e.end, e.sentence_index) for e in entities] == [
        ("He", "Person", "ner@heuristic", 0, 1, 0),
        ("her", "Person", "ner@heuristic", 2, 3, 0),
    ]
    assert entities[0].embedding is not None
    assert entities[1].embedding is not None
    np.testing.assert_array_equal(entities[0].embedding, emb_he)
    np.testing.assert_array_equal(entities[1].embedding, emb_her)


def test_ner_pipeline_step_skips_pronouns_already_covered_by_entities(monkeypatch: pytest.MonkeyPatch):
    doc_en = _make_tokenized_doc(
        "doc-covered",
        [("He", None), ("and", None), ("she", None), ("left", None)],
    )
    doc_fr = _make_tokenized_doc(
        "doc-fr",
        [("He", None)],
        language="fr",
    )

    def fake_process(docs: list[Document]) -> None:
        for d in docs:
            assert d.text is not None
            # Single-token entity covering "He" (start=0, end=1)
            d.text.add_annotation(
                content="He",
                type_=AnnotationTypes.ENTITY,
                value="Person",
                start=0,
                end=1,
                source="ner@test",
                sentence_index=0,
            )
            # Multi-token entity covering "and she" (start=1, end=3)
            d.text.add_annotation(
                content="and she",
                type_=AnnotationTypes.ENTITY,
                value="Person",
                start=1,
                end=3,
                source="ner@test",
                sentence_index=0,
            )

    monkeypatch.setattr(ner_module, "get_ner_model", lambda: SimpleNamespace(process=fake_process))

    doc_en2 = _make_tokenized_doc("doc-mixed", [("He", None), ("saw", None), ("him", None)])

    def fake_process_mixed(docs: list[Document]) -> None:
        for d in docs:
            assert d.text is not None
            if d.id == "doc-covered":
                fake_process([d])
            else:
                d.text.add_annotation(
                    content="He",
                    type_=AnnotationTypes.ENTITY,
                    value="Person",
                    start=0,
                    end=1,
                    source="ner@test",
                    sentence_index=0,
                )

    monkeypatch.setattr(ner_module, "get_ner_model", lambda: SimpleNamespace(process=fake_process_mixed))
    empty_emb = EmbeddingResult(mapping=[], sentence_embeddings=[], word_embeddings=[], token_embeddings=[])
    ner_pipeline_step(
        [
            PipelineDocument(document=doc_en, embedding=empty_emb),
            PipelineDocument(document=doc_en2, embedding=empty_emb),
            PipelineDocument(document=doc_fr, embedding=empty_emb),
        ]
    )

    assert doc_en.text is not None
    assert [(e.content, e.source) for e in doc_en.text.entities] == [
        ("He", "ner@test"),
        ("and she", "ner@test"),
    ]
    assert doc_en2.text is not None
    assert [(e.content, e.source) for e in doc_en2.text.entities] == [
        ("He", "ner@test"),
        ("him", "ner@heuristic"),
    ]
    assert doc_fr.text is not None
    assert doc_fr.text.entities == []
