"""Story 039: event arguments use clean noun-phrase spans.

Covers `EventExtractor.get_clean_np_span`: phrase chunks are used only when they are `NP`, otherwise the head's
subtree span is used, and overlapping entities resolve to the longest one containing the head token. Documents are
hand-parsed; no model is loaded.
"""

import pytest

from lang3s.nlp.pipeline.event._extractor import EventExtractor
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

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

ATTACKED_BY_SENATOR_FROM_TEXAS: list[Word] = [
    *ATTACKED_BY_SENATOR,
    ("from", "from", "ADP", "prep", 6),
    ("Texas", "Texas", "PROPN", "pobj", 7),
]


def make_doc(words: list[Word]) -> Document:
    """Build a hand-parsed single-sentence document with char offsets on every token."""
    content = " ".join(w[0] for w in words)
    doc = Document.create_text_document(document_id="doc-039", document_title="NP spans", text_content=content)
    doc.text.add_annotation(
        content=content,
        start=0,
        end=len(words),
        sentence_index=0,
        type_=AnnotationTypes.SENTENCE,
        value="sentence",
        source="test",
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
            source="test",
            metadata_json={
                Metadata.LEMMA: lemma,
                Metadata.RELATION: dep,
                Metadata.HEAD: head,
                Metadata.START_CHAR: start_char,
                Metadata.END_CHAR: end_char,
            },
        )
    return doc


def add_span(doc: Document, start: int, end: int, type_: str, value: str) -> None:
    tokens = doc.text.tokens[start:end]
    doc.text.add_annotation(
        content=doc.text.content[tokens[0]["start_char"] : tokens[-1]["end_char"]],
        start=start,
        end=end,
        sentence_index=0,
        type_=type_,
        value=value,
        source="test",
    )


def senator(doc: Document):
    return doc.text.tokens[6]


# --- AC4: phrase chunks are used only when their value is NP ----------------------------------------------------


def test_non_np_phrase_chunk_falls_back_to_subtree_span():
    # AC4: a PP chunk over "by the senator" is ignored; the head's subtree span "the senator" is used.
    doc = make_doc(ATTACKED_BY_SENATOR)
    add_span(doc, 4, 7, AnnotationTypes.PHRASE_CHUNK, "PP")

    span = EventExtractor().get_clean_np_span(senator(doc))

    assert span.content == "the senator"
    assert (span.start, span.end) == (5, 7)



def test_np_phrase_chunk_is_preferred_over_overlapping_non_np_chunk():
    # AC4: with a PP chunk and an NP chunk both covering the head, the NP chunk is used.
    doc = make_doc(ATTACKED_BY_SENATOR)
    add_span(doc, 4, 7, AnnotationTypes.PHRASE_CHUNK, "PP")
    add_span(doc, 5, 7, AnnotationTypes.PHRASE_CHUNK, "NP")

    span = EventExtractor().get_clean_np_span(senator(doc))

    assert span.content == "the senator"
    assert (span.start, span.end) == (5, 7)

    assert span.type_ == AnnotationTypes.PHRASE_CHUNK
    assert span.value == "NP"


def test_np_phrase_chunk_covering_head_is_used():
    # AC4 regression: an NP chunk covering the head is used as-is, even when narrower than the subtree.
    doc = make_doc(ATTACKED_BY_SENATOR)
    add_span(doc, 6, 7, AnnotationTypes.PHRASE_CHUNK, "NP")

    span = EventExtractor().get_clean_np_span(senator(doc))

    assert span.content == "senator"
    assert span.type_ == AnnotationTypes.PHRASE_CHUNK
    assert span.value == "NP"


def test_non_np_phrase_chunk_falls_back_to_noun_chunk():
    # AC4 (design): a non-NP chunk is skipped and the existing noun-chunk fallback still applies.
    doc = make_doc(ATTACKED_BY_SENATOR)
    add_span(doc, 4, 7, AnnotationTypes.PHRASE_CHUNK, "PP")
    add_span(doc, 5, 7, AnnotationTypes.NOUN_CHUNK, "NP")

    span = EventExtractor().get_clean_np_span(senator(doc))

    assert span.content == "the senator"
    assert span.type_ == AnnotationTypes.NOUN_CHUNK


# --- AC5: passive agent is "the senator", not "by the senator" ---------------------------------------------------


def test_passive_agent_excludes_preposition():
    # AC5: "The city was attacked by the senator" -> agent "the senator".
    doc = make_doc(ATTACKED_BY_SENATOR)
    add_span(doc, 0, 2, AnnotationTypes.PHRASE_CHUNK, "NP")
    add_span(doc, 2, 4, AnnotationTypes.PHRASE_CHUNK, "VP")
    add_span(doc, 4, 7, AnnotationTypes.PHRASE_CHUNK, "PP")

    events = EventExtractor().extract_events(doc)

    assert len(events) == 1
    event = events[0]
    assert event.trigger.content == "attacked"
    assert event.agent is not None
    assert event.agent.content == "the senator"
    assert event.patient is not None
    assert event.patient.content == "The city"


def test_passive_agent_without_chunks_uses_subtree():
    # AC5 regression: with no chunks or entities, the agent is still "the senator".
    doc = make_doc(ATTACKED_BY_SENATOR)

    event = EventExtractor().extract_events(doc)[0]

    assert event.agent is not None
    assert event.agent.content == "the senator"


# --- AC6: the longest entity containing the head token wins ------------------------------------------------------


def test_longest_entity_containing_head_is_chosen_shorter_added_first():
    # AC6: "senator" (6,7) is added before "senator from Texas" (6,9); the longer one is chosen.
    doc = make_doc(ATTACKED_BY_SENATOR_FROM_TEXAS)
    add_span(doc, 6, 7, AnnotationTypes.ENTITY, "Person")
    add_span(doc, 6, 9, AnnotationTypes.ENTITY, "Person")

    span = EventExtractor().get_clean_np_span(senator(doc))

    assert span.content == "senator from Texas"
    assert (span.start, span.end) == (6, 9)


def test_longest_entity_containing_head_is_chosen_longer_added_first():
    # AC6: annotation order does not matter; the longer entity still wins.
    doc = make_doc(ATTACKED_BY_SENATOR_FROM_TEXAS)
    add_span(doc, 6, 9, AnnotationTypes.ENTITY, "Person")
    add_span(doc, 6, 7, AnnotationTypes.ENTITY, "Person")

    span = EventExtractor().get_clean_np_span(senator(doc))

    assert span.content == "senator from Texas"
    assert (span.start, span.end) == (6, 9)


def test_longest_entity_with_earlier_start_is_chosen():
    # AC6: "senator" (6,7) and "the senator" (5,7) both contain the head; "the senator" is longest.
    doc = make_doc(ATTACKED_BY_SENATOR)
    add_span(doc, 6, 7, AnnotationTypes.ENTITY, "Person")
    add_span(doc, 5, 7, AnnotationTypes.ENTITY, "Person")

    span = EventExtractor().get_clean_np_span(senator(doc))

    assert span.content == "the senator"


def test_equal_length_entities_tie_breaks_on_earliest_start():
    # AC6 (design): equally long entities containing the head resolve to the earliest start.
    doc = make_doc(ATTACKED_BY_SENATOR_FROM_TEXAS)
    add_span(doc, 6, 8, AnnotationTypes.ENTITY, "Person")
    add_span(doc, 5, 7, AnnotationTypes.ENTITY, "Person")

    span = EventExtractor().get_clean_np_span(senator(doc))

    assert (span.start, span.end) == (5, 7)
    assert span.content == "the senator"


def test_entity_is_preferred_over_np_chunk():
    # AC6 (design): entities still take priority over phrase chunks.
    doc = make_doc(ATTACKED_BY_SENATOR_FROM_TEXAS)
    add_span(doc, 5, 7, AnnotationTypes.PHRASE_CHUNK, "NP")
    add_span(doc, 6, 9, AnnotationTypes.ENTITY, "Person")

    span = EventExtractor().get_clean_np_span(senator(doc))

    assert span.type_ == AnnotationTypes.ENTITY
    assert span.content == "senator from Texas"


def test_agent_uses_longest_entity_in_extracted_event():
    # AC6 via AC5 path: the extracted agent of the passive uses the longest entity over the head.
    doc = make_doc(ATTACKED_BY_SENATOR_FROM_TEXAS)
    add_span(doc, 6, 7, AnnotationTypes.ENTITY, "Person")
    add_span(doc, 6, 9, AnnotationTypes.ENTITY, "Person")

    event = EventExtractor().extract_events(doc)[0]

    assert event.agent is not None
    assert event.agent.content == "senator from Texas"


def test_synthetic_event_misc_entity_is_ignored():
    # Story 156 AC5: synthetic event@... MISC entities from earlier events must not leak into get_clean_np_span.
    doc = make_doc(ATTACKED_BY_SENATOR_FROM_TEXAS)
    tokens = doc.text.tokens[4:9]
    doc.text.add_annotation(
        content=doc.text.content[tokens[0]["start_char"] : tokens[-1]["end_char"]],
        start=4,
        end=9,
        sentence_index=0,
        type_=AnnotationTypes.ENTITY,
        value="MISC",
        source="event@0.1.0",
    )

    span = EventExtractor().get_clean_np_span(senator(doc))

    assert span.content == "the senator"
    assert (span.start, span.end) == (5, 7)


def test_real_entity_is_preferred_over_longer_synthetic_event_misc_entity():
    doc = make_doc(ATTACKED_BY_SENATOR_FROM_TEXAS)
    tokens = doc.text.tokens[4:9]
    doc.text.add_annotation(
        content=doc.text.content[tokens[0]["start_char"] : tokens[-1]["end_char"]],
        start=4,
        end=9,
        sentence_index=0,
        type_=AnnotationTypes.ENTITY,
        value="MISC",
        source="event@0.1.0",
    )
    add_span(doc, 6, 7, AnnotationTypes.ENTITY, "Person")

    span = EventExtractor().get_clean_np_span(senator(doc))

    assert span.content == "senator"
    assert (span.start, span.end) == (6, 7)


@pytest.mark.parametrize(
    ("chunk_type", "clitic"),
    [
        (AnnotationTypes.PHRASE_CHUNK, "'s"),
        (AnnotationTypes.PHRASE_CHUNK, "’s"),
        (AnnotationTypes.NOUN_CHUNK, "’s"),
    ],
)
def test_possessive_clitic_np_chunk_falls_back_to_full_possessor_subtree(chunk_type: str, clitic: str):
    # Story 157 AC3: an NP/noun chunk starting with "'s" or "’s" must be skipped so the possessor is preserved.
    words: list[Word] = [
        ("He", "he", "PRON", "nsubj", 1),
        ("found", "find", "VERB", "ROOT", 1),
        ("BNP", "BNP", "PROPN", "poss", 4),
        (clitic, "'s", "PART", "case", 2),
        ("policies", "policy", "NOUN", "dobj", 1),
    ]
    doc = make_doc(words)
    add_span(doc, 3, 5, chunk_type, "NP")

    span = EventExtractor().get_clean_np_span(doc.text.tokens[4])

    assert span.content == f"BNP {clitic} policies"
    assert (span.start, span.end) == (2, 5)

