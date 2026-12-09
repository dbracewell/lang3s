import pytest

from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, Text


def test_get_token_for_char_offset_exact_and_whitespace():
    # "Hello world"
    #  01234 5 678910
    doc = Document.create_text_document(
        document_id="doc-1",
        document_title="Test",
        text_content="Hello world",
    )
    t1 = doc.text.add_annotation(
        start=0,
        end=1,
        type_=AnnotationTypes.TOKEN,
        value="Hello",
        content="Hello",
        source="core",
        sentence_index=0,
        metadata_json={Metadata.START_CHAR: 0, Metadata.END_CHAR: 5},
    )
    t2 = doc.text.add_annotation(
        start=1,
        end=2,
        type_=AnnotationTypes.TOKEN,
        value="world",
        content="world",
        source="core",
        sentence_index=0,
        metadata_json={Metadata.START_CHAR: 6, Metadata.END_CHAR: 11},
    )

    # Offset inside "Hello"
    assert doc.text.get_token_for_char_offset(0) == t1
    assert doc.text.get_token_for_char_offset(2) == t1
    assert doc.text.get_token_for_char_offset(4) == t1

    # Offset inside "world"
    assert doc.text.get_token_for_char_offset(6) == t2
    assert doc.text.get_token_for_char_offset(9) == t2

    # Offset on whitespace between tokens (offset 5) snaps to nearest token (world)
    assert doc.text.get_token_for_char_offset(5) == t2

    # Out of bounds raises ValueError
    with pytest.raises(ValueError, match="out of bounds"):
        doc.text.get_token_for_char_offset(-1)

    with pytest.raises(ValueError, match="out of bounds"):
        doc.text.get_token_for_char_offset(20)


def test_get_token_for_char_offset_empty_text():
    text = Text(content="Hello", document_id="doc-empty", start=0, end=0)
    with pytest.raises(ValueError, match="no tokens"):
        text.get_token_for_char_offset(0)


def test_find_first_and_sources():
    doc = Document.create_text_document(
        document_id="doc-find",
        document_title="Find Test",
        text_content="The quick brown fox jumps",
    )
    words = ["The", "quick", "brown", "fox", "jumps"]
    curr = 0
    for i, w in enumerate(words):
        start_c = doc.text.content.index(w, curr)
        end_c = start_c + len(w)
        curr = end_c
        doc.text.add_annotation(
            start=i,
            end=i + 1,
            type_=AnnotationTypes.TOKEN,
            value=w,
            content=w,
            source="tokenizer",
            sentence_index=0,
            metadata_json={Metadata.START_CHAR: start_c, Metadata.END_CHAR: end_c},
        )

    # Empty string returns None
    assert doc.text.find("") is None

    # Missing text returns None
    assert doc.text.find("cat") is None

    # Match span
    span = doc.text.find("brown fox")
    assert span is not None
    assert span.start == 2
    assert span.end == 4
    assert span.content == "brown fox"

    # Annotation sources
    sources = doc.text.get_annotation_sources()
    assert sources == {"tokenizer"}


def test_tag_data():
    doc = Document.create_text_document(
        document_id="doc-mat",
        document_title="Matrix Test",
        text_content="One two. Three four.",
    )
    # Sentence 0: One two
    # Sentence 1: Three four
    sent0 = doc.text.add_annotation(
        start=0,
        end=2,
        type_=AnnotationTypes.SENTENCE,
        value="sent",
        content="One two.",
        source="core",
        sentence_index=0,
    )
    doc.text.add_annotation(
        start=0,
        end=1,
        type_=AnnotationTypes.TOKEN,
        value="One",
        content="One",
        source="core",
        sentence_index=0,
    )
    doc.text.add_annotation(
        start=1,
        end=2,
        type_=AnnotationTypes.TOKEN,
        value="two",
        content="two",
        source="core",
        sentence_index=0,
    )

    sent1 = doc.text.add_annotation(
        start=2,
        end=4,
        type_=AnnotationTypes.SENTENCE,
        value="sent",
        content="Three four.",
        source="core",
        sentence_index=1,
    )
    doc.text.add_annotation(
        start=2,
        end=3,
        type_=AnnotationTypes.TOKEN,
        value="Three",
        content="Three",
        source="core",
        sentence_index=1,
    )
    doc.text.add_annotation(
        start=3,
        end=4,
        type_=AnnotationTypes.TOKEN,
        value="four",
        content="four",
        source="core",
        sentence_index=1,
    )

    sentences, tokens, token_strs = doc.text.tag_data()
    assert len(sentences) == 2
    assert sentences[0] == sent0
    assert sentences[1] == sent1
    assert token_strs == [["One", "two"], ["Three", "four"]]


def test_interleave_trailing_annotations_and_generator_span():
    doc = Document.create_text_document(
        document_id="doc-interleave",
        document_title="Interleave",
        text_content="Hello world",
    )
    t0 = doc.text.add_annotation(
        start=0,
        end=1,
        type_=AnnotationTypes.TOKEN,
        value="INTJ",
        content="Hello",
        source="core",
        sentence_index=0,
        metadata_json={Metadata.START_CHAR: 0, Metadata.END_CHAR: 5},
    )
    t1 = doc.text.add_annotation(
        start=1,
        end=2,
        type_=AnnotationTypes.TOKEN,
        value="NOUN",
        content="world",
        source="core",
        sentence_index=0,
        metadata_json={Metadata.START_CHAR: 6, Metadata.END_CHAR: 11},
    )
    ent1 = doc.text.add_annotation(
        start=1,
        end=2,
        type_=AnnotationTypes.ENTITY,
        value="LOC",
        content="world",
        source="ner",
        sentence_index=0,
    )
    ent2 = doc.text.add_annotation(
        start=1,
        end=2,
        type_=AnnotationTypes.ENTITY,
        value="MISC",
        content="world",
        source="ner",
        sentence_index=0,
    )

    interleaved = doc.text.interleave(AnnotationTypes.ENTITY)
    assert interleaved == [t0, ent1, ent2]

    span = doc.text.create_span_from_annotations((t for t in [t0, t1]), source="test")
    assert span.start == 0
    assert span.end == 2
    assert span.content == "Hello world"


def test_ontology_exact_type_and_acronym_sieve():
    import torch

    from lang3s.nlp.language import get_language
    from lang3s.nlp.ontology import Ontology
    from lang3s.nlp.pipeline.coref._indoc_coref import _apply_nominal_sieve

    assert Ontology.is_ontology_type("Person", "Person") is True
    assert Ontology.is_ontology_type("ALL.Entity.Person", "Person") is True

    lang = get_language("en")
    bob = {"text": "Bob", "ner_idx": 1, "pos_idx": 12}
    bill = {"text": "Bill", "ner_idx": 1, "pos_idx": 12}
    scores = torch.tensor([0.0, -5.0])
    assert _apply_nominal_sieve(lang, bob, [bill], scores, threshold=-1.5) == 0


def test_text_annotation_equality_with_populated_cache():
    doc = Document.create_text_document(
        document_id="doc-eq",
        document_title="Eq Test",
        text_content="He saw her.",
    )
    t1 = doc.text.add_annotation(
        start=0,
        end=1,
        type_=AnnotationTypes.TOKEN,
        value="PRON",
        content="He",
        source="core",
        sentence_index=0,
    )
    t2 = doc.text.add_annotation(
        start=2,
        end=3,
        type_=AnnotationTypes.TOKEN,
        value="PRON",
        content="her",
        source="core",
        sentence_index=0,
    )
    doc.text.add_annotation(
        start=0,
        end=1,
        type_=AnnotationTypes.ENTITY,
        value="Person",
        content="He",
        source="ner@gliner",
        sentence_index=0,
    )
    doc.text.add_annotation(
        start=2,
        end=3,
        type_=AnnotationTypes.ENTITY,
        value="Person",
        content="her",
        source="ner@gliner",
        sentence_index=0,
    )

    # Populating .entities caches self-referential token entries in _annotations
    assert len(t1.entities) == 1
    assert len(t2.entities) == 1

    assert t1 == t1
    assert t1 != t2
    assert t1 != "not-an-annotation"

    same_id_copy = t1.model_copy()
    assert t1 == same_id_copy
