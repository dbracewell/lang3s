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
    cursor = 0
    for index, (word, lemma, pos, dep, head) in enumerate(words):
        start_char = doc.text.content.index(word, cursor)
        end_char = start_char + len(word)
        cursor = end_char
        doc.text.add_annotation(
            content=word,
            start=index,
            end=index + 1,
            sentence_index=0,
            type_=AnnotationTypes.TOKEN,
            value=pos,
            source="test",
            metadata_json={
                Metadata.LEMMA: lemma,
                Metadata.RELATION: dep,
                Metadata.HEAD: head,
                Metadata.START_CHAR: start_char,
                Metadata.END_CHAR: end_char,
            },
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


def add_event_trigger(doc: Document, start: int, end: int, leaf: str) -> None:
    assert doc.text is not None
    content = " ".join(tok.content for tok in doc.text.tokens[start:end])
    doc.text.add_annotation(
        content=content,
        start=start,
        end=end,
        sentence_index=0,
        type_="event_trigger",
        value=leaf,
        source="event_trigger@test",
    )


def test_ml_event_trigger_overrides_lexicon_and_supports_multitoken():
    doc = make_doc(
        [
            ("She", "she", "PRON", "nsubj", 1),
            ("had", "have", "VERB", "ROOT", 1),
            ("a", "a", "DET", "det", 3),
            ("car", "car", "NOUN", "dobj", 1),
        ],
        [(0, 1, "Person")],
    )
    add_event_trigger(doc, 1, 2, "Possession")

    events = EventExtractor().extract_events(doc)
    assert len(events) == 1
    assert events[0].type_ == "Possession"
    assert events[0].agent is not None and events[0].agent.content == "She"
    assert events[0].patient is not None and events[0].patient.content == "a car"

    # Multi-token trigger span ("lay off") resolves arguments via trigger.head
    doc_multi = make_doc(
        [
            ("Acme", "Acme", "PROPN", "nsubj", 1),
            ("laid", "lay", "VERB", "ROOT", 1),
            ("off", "off", "ADP", "prt", 1),
            ("workers", "worker", "NOUN", "dobj", 1),
        ],
        [(0, 1, "Organization")],
    )
    add_event_trigger(doc_multi, 1, 3, "Termination")

    multi_events = EventExtractor().extract_events(doc_multi)
    assert len(multi_events) == 1
    assert multi_events[0].type_ == "Termination"
    assert multi_events[0].trigger.content == "laid off"
    assert multi_events[0].agent is not None and multi_events[0].agent.content == "Acme"
    assert multi_events[0].patient is not None and multi_events[0].patient.content == "workers"


def test_light_verb_and_infinitival_agent_recovery():
    doc = make_doc(
        [
            ("The", "the", "DET", "det", 1),
            ("CEO", "CEO", "PROPN", "nsubj", 2),
            ("made", "make", "VERB", "ROOT", 2),
            ("a", "a", "DET", "det", 5),
            ("bold", "bold", "ADJ", "amod", 5),
            ("decision", "decision", "NOUN", "dobj", 2),
            ("to", "to", "PART", "aux", 7),
            ("resign", "resign", "VERB", "acl", 5),
            ("on", "on", "ADP", "prep", 7),
            ("Friday", "Friday", "PROPN", "pobj", 8),
        ],
        [(1, 2, "Person"), (9, 10, "Date")],
    )
    add_event_trigger(doc, 5, 6, "Mental_change")
    add_event_trigger(doc, 7, 8, "Termination")

    events = EventExtractor().extract_events(doc)
    by_type = {e.type_: e for e in events}
    assert set(by_type) == {"Mental_change", "Termination"}
    assert by_type["Mental_change"].agent is not None
    assert by_type["Mental_change"].agent.content == "CEO"
    assert by_type["Termination"].agent is not None
    assert by_type["Termination"].agent.content == "CEO"
    assert by_type["Termination"].time is not None
    assert by_type["Termination"].time.content == "Friday"


def test_multi_anchor_context_light_verb_patient_nested_pp_and_facility():
    # 1. Governing light verb carries time/location for nominal trigger "investigation"
    doc_lv = make_doc(
        [
            ("Police", "Police", "PROPN", "nsubj", 1),
            ("launched", "launch", "VERB", "ROOT", 1),
            ("an", "an", "DET", "det", 3),
            ("investigation", "investigation", "NOUN", "dobj", 1),
            ("into", "into", "ADP", "prep", 3),
            ("fraud", "fraud", "NOUN", "pobj", 4),
            ("in", "in", "ADP", "prep", 1),
            ("New", "New", "PROPN", "compound", 8),
            ("York", "York", "PROPN", "pobj", 6),
            ("on", "on", "ADP", "prep", 1),
            ("Monday", "Monday", "PROPN", "pobj", 9),
        ],
        [(0, 1, "Organization"), (7, 9, "Location"), (10, 11, "Date")],
    )
    add_event_trigger(doc_lv, 3, 4, "Investigation")
    ev_lv = EventExtractor().extract_events(doc_lv)[0]
    assert ev_lv.agent is not None and ev_lv.agent.content == "Police"
    assert ev_lv.patient is not None and ev_lv.patient.content == "fraud"
    assert ev_lv.location is not None and ev_lv.location.content == "New York"
    assert ev_lv.time is not None and ev_lv.time.content == "Monday"

    # 2. Patient-attached location ("built [a factory in Austin]")
    doc_pat = make_doc(
        [
            ("Acme", "Acme", "PROPN", "nsubj", 1),
            ("built", "build", "VERB", "ROOT", 1),
            ("a", "a", "DET", "det", 3),
            ("factory", "factory", "NOUN", "dobj", 1),
            ("in", "in", "ADP", "prep", 3),
            ("Austin", "Austin", "PROPN", "pobj", 4),
        ],
        [(0, 1, "Organization"), (5, 6, "Location")],
    )
    add_event_trigger(doc_pat, 1, 2, "Creation")
    ev_pat = EventExtractor().extract_events(doc_pat)[0]
    assert ev_pat.location is not None and ev_pat.location.content == "Austin"

    # 3. Nested PP location ("assassinated Sadat during a parade in Cairo")
    doc_nested = make_doc(
        [
            ("Islambouli", "Islambouli", "PROPN", "nsubj", 1),
            ("assassinated", "assassinate", "VERB", "ROOT", 1),
            ("Sadat", "Sadat", "PROPN", "dobj", 1),
            ("during", "during", "ADP", "prep", 1),
            ("a", "a", "DET", "det", 5),
            ("parade", "parade", "NOUN", "pobj", 3),
            ("in", "in", "ADP", "prep", 5),
            ("Cairo", "Cairo", "PROPN", "pobj", 6),
        ],
        [(0, 1, "Person"), (2, 3, "Person"), (7, 8, "Location")],
    )
    add_event_trigger(doc_nested, 1, 2, "Killing")
    ev_nested = EventExtractor().extract_events(doc_nested)[0]
    assert ev_nested.location is not None and ev_nested.location.content == "Cairo"

    # 4. Facility entity recognized as location
    doc_fac = make_doc(
        [
            ("She", "she", "PRON", "nsubj", 1),
            ("had", "have", "VERB", "ROOT", 1),
            ("a", "a", "DET", "det", 3),
            ("baby", "baby", "NOUN", "dobj", 1),
            ("at", "at", "ADP", "prep", 1),
            ("Memorial", "Memorial", "PROPN", "compound", 6),
            ("Hospital", "Hospital", "PROPN", "pobj", 4),
            ("on", "on", "ADP", "prep", 1),
            ("Tuesday", "Tuesday", "PROPN", "pobj", 7),
        ],
        [(0, 1, "Person"), (5, 7, "Facility"), (8, 9, "Date")],
    )
    add_event_trigger(doc_fac, 1, 2, "Birth")
    ev_fac = EventExtractor().extract_events(doc_fac)[0]
    assert ev_fac.location is not None and ev_fac.location.content == "Memorial Hospital"
    assert ev_fac.time is not None and ev_fac.time.content == "Tuesday"


def test_context_anchor_precedence_trigger_beats_light_verb_beats_patient():
    # Trigger PP ("in Boston") beats governing light-verb PP ("in New York") and patient PP ("in Austin")
    doc = make_doc(
        [
            ("Police", "Police", "PROPN", "nsubj", 1),
            ("launched", "launch", "VERB", "ROOT", 1),
            ("an", "an", "DET", "det", 3),
            ("investigation", "investigation", "NOUN", "dobj", 1),
            ("into", "into", "ADP", "prep", 3),
            ("fraud", "fraud", "NOUN", "pobj", 4),
            ("in", "in", "ADP", "prep", 5),
            ("Austin", "Austin", "PROPN", "pobj", 6),
            ("in", "in", "ADP", "prep", 1),
            ("New", "New", "PROPN", "compound", 10),
            ("York", "York", "PROPN", "pobj", 8),
            ("in", "in", "ADP", "prep", 3),
            ("Boston", "Boston", "PROPN", "pobj", 11),
        ],
        [(0, 1, "Organization"), (7, 8, "Location"), (9, 11, "Location"), (12, 13, "Location")],
    )
    add_event_trigger(doc, 3, 4, "Investigation")
    ev = EventExtractor().extract_events(doc)[0]
    assert ev.location is not None and ev.location.content == "Boston"

    # Without a direct trigger modifier, governing light verb ("in New York") beats patient ("in Austin")
    doc_no_trig_loc = make_doc(
        [
            ("Police", "Police", "PROPN", "nsubj", 1),
            ("launched", "launch", "VERB", "ROOT", 1),
            ("an", "an", "DET", "det", 3),
            ("investigation", "investigation", "NOUN", "dobj", 1),
            ("into", "into", "ADP", "prep", 3),
            ("fraud", "fraud", "NOUN", "pobj", 4),
            ("in", "in", "ADP", "prep", 5),
            ("Austin", "Austin", "PROPN", "pobj", 6),
            ("in", "in", "ADP", "prep", 1),
            ("New", "New", "PROPN", "compound", 10),
            ("York", "York", "PROPN", "pobj", 8),
        ],
        [(0, 1, "Organization"), (7, 8, "Location"), (9, 11, "Location")],
    )
    add_event_trigger(doc_no_trig_loc, 3, 4, "Investigation")
    ev2 = EventExtractor().extract_events(doc_no_trig_loc)[0]
    assert ev2.location is not None and ev2.location.content == "New York"
