"""Story 110 (AC1, AC6): sieve mention extraction from hand-built documents.

``extract_sieve_mentions(document)`` walks every sentence's constituent tree (``build_constituent_tree``) in
left-to-right breadth-first order and returns ordered ``SieveMention`` records for entity annotations, ``NP`` nodes and
pronouns. Non-coreferent entity types (dates, cardinals, ...), pleonastic ``it`` and duplicate spans are dropped.

Every document here is hand-built (no spaCy model, no ``coref.pt``) and the gender lexicon is a tiny in-memory one.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest

from lang3s.nlp.pipeline.coref import mention_gender as _mention_gender
from lang3s.nlp.pipeline.coref.gender_lexicon import GenderLexicon
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention, extract_sieve_mentions
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

# --------------------------------------------------------------------------------------------------------------------
# Hand-built documents
# --------------------------------------------------------------------------------------------------------------------


@dataclass
class Tok:
    """A token spec; ``head`` is a sentence-local index (``None`` means the token is its own head)."""

    text: str
    pos: str
    tag: str = ""
    dep: str = ""
    head: int | None = None
    meta: dict[str, Any] = field(default_factory=dict)


def _build(
    sentences: list[list[Tok]],
    entities: Sequence[tuple[int, int, str]] = (),
    noun_chunks: Sequence[tuple[int, int]] = (),
) -> Document:
    """Build a Document; ``entities`` are ``(start, end, value)`` and ``noun_chunks`` ``(start, end)`` token offsets."""
    flat = [t for sent in sentences for t in sent]
    text = " ".join(t.text for t in flat)
    doc = Document.create_text_document(
        document_id="doc-sieve-mentions",
        document_title="Sieve mentions",
        text_content=text,
        document_metadata={"language": "en"},
    )
    char = 0
    char_spans: list[tuple[int, int]] = []
    for t in flat:
        char_spans.append((char, char + len(t.text)))
        char += len(t.text) + 1
    sentence_of: dict[int, int] = {}
    offset = 0
    for s_idx, sent in enumerate(sentences):
        doc.text.add_annotation(
            start=offset,
            end=offset + len(sent),
            type_=AnnotationTypes.SENTENCE,
            value="sentence",
            content=" ".join(t.text for t in sent),
            source="core",
            sentence_index=s_idx,
        )
        for local, t in enumerate(sent):
            idx = offset + local
            sentence_of[idx] = s_idx
            metadata: dict[str, Any] = {
                Metadata.TAG: t.tag,
                Metadata.RELATION: t.dep or ("ROOT" if t.head is None else "dep"),
                Metadata.HEAD: offset + (local if t.head is None else t.head),
                Metadata.LEMMA: t.text.lower().rstrip("."),
                Metadata.START_CHAR: char_spans[idx][0],
                Metadata.END_CHAR: char_spans[idx][1],
            }
            metadata.update(t.meta)
            doc.text.add_annotation(
                start=idx,
                end=idx + 1,
                type_=AnnotationTypes.TOKEN,
                value=t.pos,
                content=t.text,
                source="core",
                sentence_index=s_idx,
                metadata_json=metadata,
            )
        offset += len(sent)
    for start, end, value in entities:
        doc.text.add_annotation(
            start=start,
            end=end,
            type_=AnnotationTypes.ENTITY,
            value=value,
            content=" ".join(t.text for t in flat[start:end]),
            source="ner",
            sentence_index=sentence_of[start],
        )
    for start, end in noun_chunks:
        doc.text.add_annotation(
            start=start,
            end=end,
            type_=AnnotationTypes.NOUN_CHUNK,
            value="NP",
            content=" ".join(t.text for t in flat[start:end]),
            source="core",
            sentence_index=sentence_of[start],
        )
    return doc


PERSON = {Metadata.ENT_TYPE: "PERSON"}
ORG = {Metadata.ENT_TYPE: "ORG"}


def _father_sentence() -> list[Tok]:
    """``The father of the boy saw Mary .`` (tokens 0-7): BFS order is ``The father``, ``Mary``, ``the boy``."""
    return [
        Tok("The", "DET", "DT", "det", 1),
        Tok("father", "NOUN", "NN", "nsubj", 5),
        Tok("of", "ADP", "IN", "prep", 1),
        Tok("the", "DET", "DT", "det", 4),
        Tok("boy", "NOUN", "NN", "pobj", 2),
        Tok("saw", "VERB", "VBD", "ROOT"),
        Tok("Mary", "PROPN", "NNP", "dobj", 5, PERSON),
        Tok(".", "PUNCT", ".", "punct", 5),
    ]


def _pronoun_sentence(pronoun: str, verb: str = "smiled", tag: str = "PRP") -> list[Tok]:
    """``<pronoun> <verb> .``"""
    return [
        Tok(pronoun, "PRON", tag, "nsubj", 1),
        Tok(verb, "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", 1),
    ]


def _texts(mentions: Sequence[SieveMention]) -> list[str]:
    return [m.text for m in mentions]


def _by_span(mentions: Sequence[SieveMention], start: int, end: int) -> list[SieveMention]:
    return [m for m in mentions if (m.start, m.end) == (start, end)]


@pytest.fixture(autouse=True)
def empty_lexicon(monkeypatch: pytest.MonkeyPatch) -> GenderLexicon:
    """Default every test to an empty in-memory lexicon so the bundled data is never read."""
    lex = GenderLexicon(data={"given_names": {}, "heads": {}, "phrases": {}}, person_nouns=(), group_nouns=())
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    return lex


# --------------------------------------------------------------------------------------------------------------------
# AC1: ordering (sentence order, then left-to-right breadth-first tree order)
# --------------------------------------------------------------------------------------------------------------------


def test_mentions_follow_breadth_first_tree_order_within_a_sentence():
    doc = _build([_father_sentence()], entities=[(6, 7, "PERSON")])

    mentions = extract_sieve_mentions(doc)

    # ``the boy`` sits deeper (under the subject's PP) than the object ``Mary``, so BFS visits ``Mary`` first.
    assert _texts(mentions) == ["The father", "Mary", "the boy"]


def test_mentions_follow_sentence_order_across_sentences():
    doc = _build(
        [_father_sentence(), _pronoun_sentence("He")],
        entities=[(6, 7, "PERSON")],
    )

    mentions = extract_sieve_mentions(doc)

    assert _texts(mentions) == ["The father", "Mary", "the boy", "He"]
    assert [m.sentence_index for m in mentions] == [0, 0, 0, 1]


def test_mention_index_matches_its_position():
    doc = _build([_father_sentence(), _pronoun_sentence("He")], entities=[(6, 7, "PERSON")])

    mentions = extract_sieve_mentions(doc)

    assert [m.index for m in mentions] == list(range(len(mentions)))


def test_mention_records_span_text_sentence_and_head():
    doc = _build([_father_sentence()], entities=[(6, 7, "PERSON")])

    father = extract_sieve_mentions(doc)[0]

    assert isinstance(father, SieveMention)
    assert (father.start, father.end, father.sentence_index) == (0, 2, 0)
    assert father.text == "The father"
    assert father.head is not None
    assert father.head.content == "father"
    assert father.is_pronoun is False
    assert father.is_proper is False


def test_document_without_sentences_has_no_mentions():
    doc = Document.create_text_document(
        document_id="doc-empty",
        document_title="Empty",
        text_content="",
        document_metadata={"language": "en"},
    )

    assert extract_sieve_mentions(doc) == []


# --------------------------------------------------------------------------------------------------------------------
# AC1: sources (entities, NP nodes, pronouns) and duplicate spans
# --------------------------------------------------------------------------------------------------------------------


def test_entity_span_matching_an_np_node_appears_once():
    doc = _build(
        [
            [
                Tok("John", "PROPN", "NNP", "compound", 1, PERSON),
                Tok("Smith", "PROPN", "NNP", "nsubj", 2, PERSON),
                Tok("arrived", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 2),
            ]
        ],
        entities=[(0, 2, "PERSON")],
    )

    mentions = extract_sieve_mentions(doc)

    john = _by_span(mentions, 0, 2)
    assert len(john) == 1
    assert john[0].text == "John Smith"
    assert john[0].is_entity is True
    assert john[0].is_proper is True
    assert john[0].ner_types == {"PERSON"}
    assert len({(m.start, m.end) for m in mentions}) == len(mentions)


def test_entity_inside_a_larger_np_is_its_own_mention():
    doc = _build(
        [
            [
                Tok("The", "DET", "DT", "det", 2),
                Tok("Acme", "PROPN", "NNP", "compound", 2, ORG),
                Tok("board", "NOUN", "NN", "nsubj", 3),
                Tok("met", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 3),
            ]
        ],
        entities=[(1, 2, "ORG")],
        noun_chunks=[(0, 3)],
    )

    mentions = extract_sieve_mentions(doc)

    # The constituent tree has only the NP ``The Acme board``; ``Acme`` comes from the entity annotation alone.
    assert len(_by_span(mentions, 0, 3)) == 1
    acme = _by_span(mentions, 1, 2)
    assert len(acme) == 1
    assert acme[0].is_entity is True
    assert acme[0].ner_types == {"ORG"}


def test_np_without_entity_is_not_an_entity_mention():
    doc = _build([_father_sentence()], entities=[(6, 7, "PERSON")])

    mentions = extract_sieve_mentions(doc)

    father, mary, boy = mentions
    assert father.is_entity is False
    assert boy.is_entity is False
    assert mary.is_entity is True


def test_possessive_pronoun_inside_np_is_a_mention():
    doc = _build(
        [
            [
                Tok("John", "PROPN", "NNP", "nsubj", 1, PERSON),
                Tok("met", "VERB", "VBD", "ROOT"),
                Tok("his", "PRON", "PRP$", "poss", 3),
                Tok("sister", "NOUN", "NN", "dobj", 1),
                Tok(".", "PUNCT", ".", "punct", 1),
            ]
        ],
        entities=[(0, 1, "PERSON")],
    )

    mentions = extract_sieve_mentions(doc)

    his = _by_span(mentions, 2, 3)
    assert len(his) == 1
    assert his[0].is_pronoun is True
    assert _texts(mentions)[0] == "John"


def test_organization_entity_is_flagged_collective():
    doc = _build(
        [
            [
                Tok("Acme", "PROPN", "NNP", "nsubj", 1, ORG),
                Tok("hired", "VERB", "VBD", "ROOT"),
                Tok("Bob", "PROPN", "NNP", "dobj", 1, PERSON),
                Tok(".", "PUNCT", ".", "punct", 1),
            ]
        ],
        entities=[(0, 1, "ORG"), (2, 3, "PERSON")],
    )

    acme, bob = extract_sieve_mentions(doc)

    assert acme.text == "Acme"
    assert acme.is_collective is True
    assert acme.ner_types == {"ORG"}
    assert bob.is_collective is False
    assert bob.ner_types == {"PERSON"}
    assert bob.animacies == {"animate"}


# --------------------------------------------------------------------------------------------------------------------
# AC1 / AC2: per-mention attributes that clusters accumulate
# --------------------------------------------------------------------------------------------------------------------


def test_masculine_pronoun_attributes():
    doc = _build([_pronoun_sentence("He")])

    (he,) = extract_sieve_mentions(doc)

    assert he.is_pronoun is True
    assert he.genders == {"Masc"}
    assert he.numbers == {"Sing"}
    assert he.persons == {"3"}
    assert he.animacies == {"animate"}


def test_feminine_pronoun_attributes():
    doc = _build([_pronoun_sentence("She")])

    (she,) = extract_sieve_mentions(doc)

    assert she.genders == {"Fem"}
    assert she.numbers == {"Sing"}


def test_plural_pronoun_attributes():
    doc = _build([_pronoun_sentence("They")])

    (they,) = extract_sieve_mentions(doc)

    assert they.is_pronoun is True
    assert they.numbers == {"Plur"}
    assert they.persons == {"3"}


def test_first_person_pronoun_attributes():
    doc = _build([_pronoun_sentence("I")])

    (i,) = extract_sieve_mentions(doc)

    assert i.is_pronoun is True
    assert i.persons == {"1"}
    assert i.numbers == {"Sing"}


def test_plural_common_noun_is_plural():
    doc = _build(
        [
            [
                Tok("The", "DET", "DT", "det", 1),
                Tok("dogs", "NOUN", "NNS", "nsubj", 2),
                Tok("barked", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 2),
            ]
        ]
    )

    (dogs,) = extract_sieve_mentions(doc)

    assert dogs.numbers == {"Plur"}
    assert dogs.is_pronoun is False


def test_inanimate_common_noun_is_inanimate():
    doc = _build(
        [
            [
                Tok("The", "DET", "DT", "det", 1),
                Tok("table", "NOUN", "NN", "nsubj", 2),
                Tok("broke", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 2),
            ]
        ]
    )

    (table,) = extract_sieve_mentions(doc)

    assert table.animacies == {"inanimate"}
    assert table.numbers == {"Sing"}


def test_extracted_mentions_have_no_speakers_by_default():
    doc = _build([_father_sentence()], entities=[(6, 7, "PERSON")])

    assert all(m.speakers == set() for m in extract_sieve_mentions(doc))


# --------------------------------------------------------------------------------------------------------------------
# AC1: exclusions (non-coref entity types, pleonastic it)
# --------------------------------------------------------------------------------------------------------------------


def test_date_entity_is_excluded():
    doc = _build(
        [
            [
                Tok("John", "PROPN", "NNP", "nsubj", 1, PERSON),
                Tok("left", "VERB", "VBD", "ROOT"),
                Tok("on", "ADP", "IN", "prep", 1),
                Tok("Monday", "PROPN", "NNP", "pobj", 2, {Metadata.ENT_TYPE: "DATE"}),
                Tok(".", "PUNCT", ".", "punct", 1),
            ]
        ],
        entities=[(0, 1, "PERSON"), (3, 4, "DATE")],
    )

    assert _texts(extract_sieve_mentions(doc)) == ["John"]


def test_cardinal_entity_is_excluded():
    doc = _build(
        [
            [
                Tok("She", "PRON", "PRP", "nsubj", 1),
                Tok("bought", "VERB", "VBD", "ROOT"),
                Tok("three", "NUM", "CD", "dobj", 1, {Metadata.ENT_TYPE: "CARDINAL"}),
                Tok(".", "PUNCT", ".", "punct", 1),
            ]
        ],
        entities=[(2, 3, "CARDINAL")],
    )

    assert _texts(extract_sieve_mentions(doc)) == ["She"]


@pytest.mark.parametrize("entity_type", ["MONEY", "PERCENT", "TIME"])
def test_other_non_coref_entity_types_are_excluded(entity_type: str):
    doc = _build(
        [
            [
                Tok("It", "PRON", "PRP", "nsubj", 1),
                Tok("cost", "VERB", "VBD", "ROOT"),
                Tok("plenty", "NOUN", "NN", "dobj", 1, {Metadata.ENT_TYPE: entity_type}),
                Tok(".", "PUNCT", ".", "punct", 1),
            ]
        ],
        entities=[(2, 3, entity_type)],
    )

    assert _texts(extract_sieve_mentions(doc)) == ["It"]


def test_np_with_non_coref_token_entity_type_is_excluded_without_entity_annotation():
    doc = _build(
        [
            [
                Tok("Tuesday", "PROPN", "NNP", "nsubj", 1, {Metadata.ENT_TYPE: "DATE"}),
                Tok("was", "AUX", "VBD", "ROOT"),
                Tok("cold", "ADJ", "JJ", "acomp", 1),
                Tok(".", "PUNCT", ".", "punct", 1),
            ]
        ]
    )

    assert extract_sieve_mentions(doc) == []


def test_expletive_it_is_excluded():
    doc = _build(
        [
            [
                Tok("It", "PRON", "PRP", "expl", 2),
                Tok("is", "AUX", "VBZ", "aux", 2),
                Tok("raining", "VERB", "VBG", "ROOT", None, {Metadata.LEMMA: "rain"}),
                Tok(".", "PUNCT", ".", "punct", 2),
            ]
        ]
    )

    assert extract_sieve_mentions(doc) == []


def test_weather_it_subject_is_excluded():
    doc = _build(
        [
            [
                Tok("It", "PRON", "PRP", "nsubj", 1),
                Tok("rained", "VERB", "VBD", "ROOT", None, {Metadata.LEMMA: "rain"}),
                Tok(".", "PUNCT", ".", "punct", 1),
            ]
        ]
    )

    assert extract_sieve_mentions(doc) == []


def test_referential_it_is_kept():
    doc = _build(
        [
            [
                Tok("The", "DET", "DT", "det", 1),
                Tok("box", "NOUN", "NN", "nsubj", 2),
                Tok("fell", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 2),
            ],
            _pronoun_sentence("It", verb="broke"),
        ]
    )

    mentions = extract_sieve_mentions(doc)

    assert _texts(mentions) == ["The box", "It"]
    assert mentions[1].is_pronoun is True


# --------------------------------------------------------------------------------------------------------------------
# Story 113 review triage: a speech-context speaker that heads no tree NP still yields a mention
# --------------------------------------------------------------------------------------------------------------------


def _unlabelled_transcript_sentence() -> list[Tok]:
    """``JOHNSON : Keir Starmer told me , " You are wrong . "`` (tokens 0-12).

    ``JOHNSON`` is a bare ``PROPN`` transcript label (no entity) attached to ``Starmer`` as a ``compound``, so the
    constituent tree builds no NP for it.
    """
    return [
        Tok("JOHNSON", "PROPN", "NNP", "compound", 3),
        Tok(":", "PUNCT", ":", "punct", 4),
        Tok("Keir", "PROPN", "NNP", "compound", 3, PERSON),
        Tok("Starmer", "PROPN", "NNP", "nsubj", 4, PERSON),
        Tok("told", "VERB", "VBD", "ROOT", None, {Metadata.LEMMA: "tell"}),
        Tok("me", "PRON", "PRP", "dobj", 4),
        Tok(",", "PUNCT", ",", "punct", 4),
        Tok('"', "PUNCT", "``", "punct", 4),
        Tok("You", "PRON", "PRP", "nsubj", 9),
        Tok("are", "AUX", "VBP", "ccomp", 4, {Metadata.LEMMA: "be"}),
        Tok("wrong", "ADJ", "JJ", "acomp", 9),
        Tok(".", "PUNCT", ".", "punct", 4),
        Tok('"', "PUNCT", "''", "punct", 4),
    ]


def test_transcript_speaker_label_without_a_tree_np_is_a_proper_mention():
    doc = _build([_unlabelled_transcript_sentence()], entities=[(2, 4, "PERSON")])

    mentions = extract_sieve_mentions(doc)

    label = _by_span(mentions, 0, 1)
    assert len(label) == 1, f"no single mention for the speaker label: {[(m.text, m.start, m.end) for m in mentions]}"
    assert label[0].text == "JOHNSON"
    assert label[0].is_proper is True
    assert label[0].is_pronoun is False
    assert label[0].head is not None and label[0].head.start == 0


def test_speaker_label_mention_keeps_every_other_mention_once_and_indices_dense():
    doc = _build([_unlabelled_transcript_sentence()], entities=[(2, 4, "PERSON")])

    mentions = extract_sieve_mentions(doc)

    spans = sorted((m.start, m.end) for m in mentions)
    assert spans == [(0, 1), (2, 4), (5, 6), (8, 9)]
    assert [m.index for m in mentions] == list(range(len(mentions)))
