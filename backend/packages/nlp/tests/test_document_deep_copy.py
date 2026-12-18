"""Regression tests: deep copies of a Document must rewire their own back-references.

Story 116 (real-world coref benchmark suite) evaluates the coref engine on
``gold_doc.document.model_copy(deep=True)``. ``copy.deepcopy`` treats
``weakref.ref`` objects atomically, so without rewiring, every ``document_ref``
in the copy (on the text and on all annotations) still points at the ORIGINAL
document, and any navigation through ``owner``/``document`` reads the
original's data instead of the copy's.
"""

from __future__ import annotations

import copy
import gc
from collections.abc import Callable

import numpy as np
import pytest

from lang3s.nlp.schema import AnnotationTypes, Document, Metadata


def _build_document() -> Document:
    """Hand-built two-token document with one entity and one coref link (no spaCy)."""
    doc = Document.create_text_document(
        document_id="doc-copy",
        document_title="Deep copy",
        document_metadata={"language": "en"},
        text_content="John runs",
    )
    doc.text.add_annotation(
        start=0,
        end=1,
        type_=AnnotationTypes.TOKEN,
        value="John",
        content="John",
        source="core",
        sentence_index=0,
        metadata_json={Metadata.START_CHAR: 0, Metadata.END_CHAR: 4, Metadata.HEAD: 1},
    )
    doc.text.add_annotation(
        start=1,
        end=2,
        type_=AnnotationTypes.TOKEN,
        value="runs",
        content="runs",
        source="core",
        sentence_index=0,
        metadata_json={Metadata.START_CHAR: 5, Metadata.END_CHAR: 9},
    )
    doc.text.add_annotation(
        start=0,
        end=2,
        type_=AnnotationTypes.SENTENCE,
        value="sentence",
        content="John runs",
        source="core",
        sentence_index=0,
    )
    doc.text.add_annotation(
        start=0,
        end=1,
        type_=AnnotationTypes.ENTITY,
        value="PERSON",
        content="John",
        source="core",
        sentence_index=0,
    )
    return doc


def _entity(doc: Document):
    return next(a for a in doc.text.annotations if a.type_ == AnnotationTypes.ENTITY)


def _model_copy(doc: Document) -> Document:
    return doc.model_copy(deep=True)


def _deepcopy(doc: Document) -> Document:
    return copy.deepcopy(doc)


COPIERS: list[tuple[str, Callable[[Document], Document]]] = [
    ("model_copy_deep", _model_copy),
    ("copy_deepcopy", _deepcopy),
]


@pytest.fixture(params=[c[1] for c in COPIERS], ids=[c[0] for c in COPIERS])
def copier(request: pytest.FixtureRequest) -> Callable[[Document], Document]:
    return request.param


def test_copy_text_document_ref_resolves_to_copy(copier: Callable[[Document], Document]) -> None:
    doc = _build_document()
    clone = copier(doc)

    assert clone is not doc
    assert clone.text is not doc.text
    assert clone.text.document is clone
    # Original is untouched.
    assert doc.text.document is doc


def test_copy_every_annotation_document_ref_resolves_to_copy(copier: Callable[[Document], Document]) -> None:
    doc = _build_document()
    clone = copier(doc)

    assert len(clone.text.annotations) == len(doc.text.annotations) == 4
    for annotation in clone.text.annotations:
        assert annotation.document is clone, f"{annotation.type_} {annotation.content!r} points at original"
        assert annotation.owner is clone.text
    for annotation in doc.text.annotations:
        assert annotation.document is doc
        assert annotation.owner is doc.text


def test_copy_tokens_document_ref_resolves_to_copy(copier: Callable[[Document], Document]) -> None:
    doc = _build_document()
    clone = copier(doc)

    for token in clone.text.tokens:
        assert token.document is clone
    for token in doc.text.tokens:
        assert token.document is doc


def test_lookup_through_copy_annotation_sees_copy_token_mutation(copier: Callable[[Document], Document]) -> None:
    """Navigating entity -> owner -> tokens on the copy must read the copy's tokens."""
    doc = _build_document()
    clone = copier(doc)

    clone_token = clone.text.tokens[0]
    clone_token["probe"] = "copy-only"
    clone_token.embedding = np.ones_like(clone_token.embedding)

    clone_entity = _entity(clone)
    entity_token = clone_entity.tokens[0]
    assert entity_token is clone_token
    assert entity_token["probe"] == "copy-only"
    assert np.all(entity_token.embedding == 1.0)

    # The original document's tokens are unaffected.
    original_token = _entity(doc).tokens[0]
    assert original_token is doc.text.tokens[0]
    assert original_token["probe"] is None
    assert np.all(original_token.embedding == 0.0)


def test_coref_lookup_on_copy_resolves_within_copy(copier: Callable[[Document], Document]) -> None:
    """``token.coref`` uses ``owner.get_annotation``; on a copy it must return the copy's annotation."""
    doc = _build_document()
    clone = copier(doc)

    clone_entity = _entity(clone)
    clone_token = clone.text.tokens[1]
    clone_token[Metadata.COREF] = clone_entity.id

    resolved = clone_token.coref
    assert resolved is clone_entity
    assert resolved is not _entity(doc)
    # Original token has no coref link.
    assert doc.text.tokens[1].coref is doc.text.tokens[1]


def test_parent_lookup_on_copy_returns_copy_token(copier: Callable[[Document], Document]) -> None:
    doc = _build_document()
    clone = copier(doc)

    parent = clone.text.tokens[0].parent
    assert parent is clone.text.tokens[1]
    assert parent is not doc.text.tokens[1]


def test_language_lookup_through_copy_annotation_reads_copy_metadata(copier: Callable[[Document], Document]) -> None:
    doc = _build_document()
    clone = copier(doc)

    clone.metadata_json["language"] = "es"

    assert _entity(clone).document.language == "es"
    assert _entity(doc).document.language == "en"


def test_copy_survives_original_being_garbage_collected(copier: Callable[[Document], Document]) -> None:
    doc = _build_document()
    clone = copier(doc)
    del doc
    gc.collect()

    assert clone.text.document is clone
    entity = _entity(clone)
    assert entity.document is clone
    assert [t.content for t in entity.tokens] == ["John"]


def test_copy_of_cached_annotation_reads_copy_tokens(copier: Callable[[Document], Document]) -> None:
    """Caches populated before copying must not leak original tokens into the copy."""
    doc = _build_document()
    # Warm caches on the original before copying.
    assert [t.content for t in _entity(doc).tokens] == ["John"]
    _ = _entity(doc).annotations

    clone = copier(doc)
    clone.text.tokens[0]["probe"] = "copy-only"

    entity_token = _entity(clone).tokens[0]
    assert entity_token is clone.text.tokens[0]
    assert entity_token["probe"] == "copy-only"
    assert doc.text.tokens[0]["probe"] is None
