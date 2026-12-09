from types import SimpleNamespace

import numpy as np

from lang3s.nlp.pipeline.event import event_extraction_step
from lang3s.nlp.pipeline.event._extractor import EventExtractor
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata


def make_doc(words, entities):
    doc = Document.create_text_document(
        document_id="test", document_title="test", text_content=" ".join(w[0] for w in words)
    )
    doc.text.add_annotation(
        content=doc.text.content,
        start=0,
        end=len(words),
        sentence_index=0,
        type_=AnnotationTypes.SENTENCE,
        value="sentence",
        source="test",
    )
    for index, (word, lemma, pos, dep, head) in enumerate(words):
        doc.text.add_annotation(
            content=word,
            start=index,
            end=index + 1,
            sentence_index=0,
            type_=AnnotationTypes.TOKEN,
            value=pos,
            source="test",
            metadata_json={Metadata.LEMMA: lemma, Metadata.RELATION: dep, Metadata.HEAD: head},
        )
    for start, end, label in entities:
        doc.text.add_annotation(
            content=" ".join(w[0] for w in words[start:end]),
            start=start,
            end=end,
            sentence_index=0,
            type_=AnnotationTypes.ENTITY,
            value=label,
            source="ner",
        )
    return doc


def test_attaches_context_and_persists_metadata():
    doc = make_doc(
        [
            ("Alice", "Alice", "PROPN", "nsubj", 1),
            ("met", "meet", "VERB", "ROOT", 1),
            ("in", "in", "ADP", "prep", 1),
            ("Paris", "Paris", "PROPN", "pobj", 2),
            ("on", "on", "ADP", "prep", 1),
            ("Monday", "Monday", "PROPN", "pobj", 4),
        ],
        [(0, 1, "PERSON"), (3, 4, "GPE"), (5, 6, "DATE")],
    )
    event = EventExtractor().extract_events(doc)[0]
    assert event.location.content == "Paris"
    assert event.time.content == "Monday"
    event_extraction_step([SimpleNamespace(document=doc)])
    frame = doc.text.annotations_of_type(AnnotationTypes.EVENT)[0]
    assert frame[Metadata.LOCATION] == event.location.id
    assert frame[Metadata.TIME_TEXT] == "Monday"


def test_clause_boundaries_and_gpe_subject():
    doc = make_doc(
        [
            ("France", "France", "PROPN", "nsubj", 1),
            ("attacked", "attack", "VERB", "ROOT", 1),
            ("and", "and", "CCONJ", "cc", 1),
            ("Alice", "Alice", "PROPN", "nsubj", 4),
            ("resigned", "resign", "VERB", "conj", 1),
            ("in", "in", "ADP", "prep", 4),
            ("Paris", "Paris", "PROPN", "pobj", 5),
        ],
        [(0, 1, "GPE"), (3, 4, "PERSON"), (6, 7, "GPE")],
    )
    events = EventExtractor().extract_events(doc)
    assert events[0].location is None
    assert events[1].location.content == "Paris"


def test_nominal_direct_modifier_precedence_and_missing_ner():
    words = [
        ("Their", "their", "PRON", "poss", 1),
        ("meeting", "meeting", "NOUN", "ROOT", 1),
        ("Monday", "Monday", "PROPN", "npadvmod", 1),
        ("on", "on", "ADP", "prep", 1),
        ("Tuesday", "Tuesday", "PROPN", "pobj", 3),
    ]
    doc = make_doc(words, [(2, 3, "DATE"), (4, 5, "DATE")])
    event = EventExtractor().extract_events(doc)[0]
    assert event.time.content == "Monday"
    assert EventExtractor().extract_events(make_doc(words, []))[0].time is None


def test_event_extraction_step_copies_trigger_embedding():
    doc_with_emb = make_doc(
        [
            ("Alice", "Alice", "PROPN", "nsubj", 1),
            ("met", "meet", "VERB", "ROOT", 1),
            ("Bob", "Bob", "PROPN", "dobj", 1),
        ],
        [(0, 1, "PERSON"), (2, 3, "PERSON")],
    )
    assert doc_with_emb.text is not None
    trigger_emb = np.array([0.25, 0.5, 0.75], dtype=np.float32)
    doc_with_emb.text.tokens[1].embedding = trigger_emb

    event_extraction_step([SimpleNamespace(document=doc_with_emb)])  # type: ignore[list-item]
    frames = doc_with_emb.text.annotations_of_type(AnnotationTypes.EVENT)
    assert len(frames) == 1
    assert frames[0].embedding is not None
    np.testing.assert_array_equal(frames[0].embedding, trigger_emb)

    doc_without_emb = make_doc(
        [
            ("Alice", "Alice", "PROPN", "nsubj", 1),
            ("met", "meet", "VERB", "ROOT", 1),
            ("Bob", "Bob", "PROPN", "dobj", 1),
        ],
        [(0, 1, "PERSON"), (2, 3, "PERSON")],
    )
    from lang3s.core import config

    assert doc_without_emb.text is not None
    event_extraction_step([SimpleNamespace(document=doc_without_emb)])  # type: ignore[list-item]
    frames_without = doc_without_emb.text.annotations_of_type(AnnotationTypes.EVENT)
    assert len(frames_without) == 1
    np.testing.assert_array_equal(frames_without[0].embedding, np.zeros(config.semantic_embedding_dimension))
