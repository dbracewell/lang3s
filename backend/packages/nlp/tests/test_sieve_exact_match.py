"""Story 110 (AC4, AC5, AC6): the Exact and Relaxed Exact String Match sieves.

``exact_string_match(state)`` merges non-pronoun mentions with identical normalized text, but tokens that are
ambiguous in lower case (``US``, ``IT``, ``WHO``, ``May``, ``AM``, ``PM``) must match with their exact casing.
``relaxed_exact_string_match(state)`` first strips relative clauses and prepositional phrases that follow the syntactic
head, then merges matching non-pronoun spans. Both sieves mutate the ``CorefState`` in place.

Documents are hand-built (no spaCy model, no ``coref.pt``) and the gender lexicon is a tiny in-memory one.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest

from lang3s.nlp.pipeline.coref import mention_gender as _mention_gender
from lang3s.nlp.pipeline.coref.gender_lexicon import GenderLexicon
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention, extract_sieve_mentions
from lang3s.nlp.pipeline.coref.sieve_passes import exact_string_match, relaxed_exact_string_match
from lang3s.nlp.pipeline.coref.sieve_state import CorefState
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
        document_id="doc-sieve-exact-match",
        document_title="Sieve exact match",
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


ORG = {Metadata.ENT_TYPE: "ORG"}
PERSON = {Metadata.ENT_TYPE: "PERSON"}


def _det_noun(det: str, noun: str, verb: str, *, pos: str = "NOUN", tag: str = "NN") -> list[Tok]:
    """``<det> <noun> <verb> .``"""
    return [
        Tok(det, "DET", "DT", "det", 1),
        Tok(noun, pos, tag, "nsubj", 2),
        Tok(verb, "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", 2),
    ]


def _relcl(noun: str, rel_verb: str, verb: str) -> list[Tok]:
    """``The <noun> who <rel_verb> <verb> .``; the NP ``The <noun> who <rel_verb>`` is tokens 0-3."""
    return [
        Tok("The", "DET", "DT", "det", 1),
        Tok(noun, "NOUN", "NN", "nsubj", 4),
        Tok("who", "PRON", "WP", "nsubj", 3),
        Tok(rel_verb, "VERB", "VBD", "relcl", 1),
        Tok(verb, "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", 4),
    ]


def _pp(noun: str, obj: str, verb: str) -> list[Tok]:
    """``The <noun> of <obj> <verb> .``; the NP ``The <noun> of <obj>`` is tokens 0-3."""
    return [
        Tok("The", "DET", "DT", "det", 1),
        Tok(noun, "NOUN", "NN", "nsubj", 4),
        Tok("of", "ADP", "IN", "prep", 1),
        Tok(obj, "PROPN", "NNP", "pobj", 2),
        Tok(verb, "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", 4),
    ]


def _pronoun_sentence(pronoun: str, verb: str) -> list[Tok]:
    return [
        Tok(pronoun, "PRON", "PRP", "nsubj", 1),
        Tok(verb, "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", 1),
    ]


# Tokens only hold a weak reference to their Document, so keep every built document alive for the whole test.
_LIVE_DOCUMENTS: list[Document] = []


def _state(doc: Document) -> CorefState:
    _LIVE_DOCUMENTS.append(doc)
    return CorefState(extract_sieve_mentions(doc))


def _mention(state: CorefState, start: int, end: int) -> SieveMention:
    matches = [m for m in state.mentions if (m.start, m.end) == (start, end)]
    assert len(matches) == 1, f"expected one mention at {(start, end)}, got {[m.text for m in state.mentions]}"
    return matches[0]


def _same(state: CorefState, a: tuple[int, int], b: tuple[int, int]) -> bool:
    return state.find(_mention(state, *a).index) == state.find(_mention(state, *b).index)


def _m(index: int, text: str, **attrs: Any) -> SieveMention:
    """A directly built mention with a disjoint span ``[10 * index, 10 * index + len(words))``."""
    return SieveMention(
        index=index, start=10 * index, end=10 * index + len(text.split()), sentence_index=index, text=text, **attrs
    )


def _exact_pair(a: str, b: str, **attrs: Any) -> CorefState:
    state = CorefState([_m(0, a, **attrs), _m(1, b, **attrs)])
    exact_string_match(state)
    return state


@pytest.fixture(autouse=True)
def empty_lexicon(monkeypatch: pytest.MonkeyPatch) -> Iterator[GenderLexicon]:
    """Default every test to an empty in-memory lexicon so the bundled data is never read."""
    lex = GenderLexicon(data={"given_names": {}, "heads": {}, "phrases": {}}, person_nouns=(), group_nouns=())
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    yield lex
    _LIVE_DOCUMENTS.clear()


# --------------------------------------------------------------------------------------------------------------------
# AC4: Exact String Match, end to end from a Document
# --------------------------------------------------------------------------------------------------------------------


def _acme_doc() -> Document:
    """``Acme Corp hired Bob . Acme Corp grew . He smiled . He left .``"""
    return _build(
        [
            [
                Tok("Acme", "PROPN", "NNP", "compound", 1, ORG),
                Tok("Corp", "PROPN", "NNP", "nsubj", 2, ORG),
                Tok("hired", "VERB", "VBD", "ROOT"),
                Tok("Bob", "PROPN", "NNP", "dobj", 2, PERSON),
                Tok(".", "PUNCT", ".", "punct", 2),
            ],
            [
                Tok("Acme", "PROPN", "NNP", "compound", 1, ORG),
                Tok("Corp", "PROPN", "NNP", "nsubj", 2, ORG),
                Tok("grew", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 2),
            ],
            _pronoun_sentence("He", "smiled"),
            _pronoun_sentence("He", "left"),
        ],
        entities=[(0, 2, "ORG"), (3, 4, "PERSON"), (5, 7, "ORG")],
    )


def test_exact_match_merges_identical_entity_strings():
    state = _state(_acme_doc())

    exact_string_match(state)

    assert _same(state, (0, 2), (5, 7))
    assert not _same(state, (0, 2), (3, 4))


def test_exact_match_never_merges_pronouns():
    state = _state(_acme_doc())

    exact_string_match(state)

    assert not _same(state, (9, 10), (12, 13))


def test_exact_match_ignores_casing_of_ordinary_words():
    state = _state(_build([_det_noun("The", "company", "grew"), _det_noun("the", "company", "shrank")]))

    exact_string_match(state)

    assert _same(state, (0, 2), (4, 6))


def test_exact_match_does_not_merge_different_strings():
    state = _state(_build([_det_noun("The", "company", "grew"), _det_noun("The", "firm", "shrank")]))

    exact_string_match(state)

    assert len(state.clusters()) == 2


def test_exact_match_requires_exact_casing_for_who_end_to_end():
    who = _det_noun("The", "WHO", "warned", pos="PROPN", tag="NNP")
    band = _det_noun("The", "Who", "played", pos="PROPN", tag="NNP")
    state = _state(_build([who, band]))

    exact_string_match(state)

    assert not _same(state, (0, 2), (4, 6))


def test_exact_match_merges_ambiguous_token_with_same_casing_end_to_end():
    first = _det_noun("The", "WHO", "warned", pos="PROPN", tag="NNP")
    second = _det_noun("The", "WHO", "agreed", pos="PROPN", tag="NNP")
    state = _state(_build([first, second]))

    exact_string_match(state)

    assert _same(state, (0, 2), (4, 6))


def test_relaxed_forms_are_not_merged_by_the_exact_sieve():
    state = _state(_build([_relcl("man", "left", "smiled"), _det_noun("The", "man", "waved")], noun_chunks=[(0, 4)]))

    exact_string_match(state)

    assert not _same(state, (0, 4), (6, 8))


# --------------------------------------------------------------------------------------------------------------------
# AC4: Exact String Match casing rules on directly built mentions
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("US", "Us"),
        ("US", "us"),
        ("IT", "It"),
        ("WHO", "Who"),
        ("May", "may"),
        ("May", "MAY"),
        ("AM", "am"),
        ("PM", "pm"),
        ("the US Army", "the us Army"),
    ],
)
def test_ambiguous_tokens_require_exact_casing(a: str, b: str):
    state = _exact_pair(a, b)

    assert state.find(0) != state.find(1)


@pytest.mark.parametrize("text", ["US", "IT", "WHO", "May", "AM", "PM", "the US Army"])
def test_ambiguous_tokens_with_identical_casing_merge(text: str):
    state = _exact_pair(text, text)

    assert state.find(0) == state.find(1)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Apple", "APPLE"),
        ("the company", "The Company"),
        ("the US Army", "The US army"),
    ],
)
def test_non_ambiguous_tokens_match_case_insensitively(a: str, b: str):
    state = _exact_pair(a, b)

    assert state.find(0) == state.find(1)


@pytest.mark.parametrize("text", ["he", "it", "they", "US"])
def test_pronoun_mentions_with_identical_text_are_not_merged(text: str):
    state = _exact_pair(text, text, is_pronoun=True)

    assert state.find(0) != state.find(1)


def test_exact_match_respects_cluster_clashes():
    first = _m(0, "the dog", numbers=frozenset({"Sing"}))
    second = _m(1, "the dog", numbers=frozenset({"Plur"}))
    state = CorefState([first, second])

    exact_string_match(state)

    assert state.find(0) != state.find(1)


def test_exact_match_merges_every_copy_into_one_cluster():
    state = CorefState([_m(0, "Acme"), _m(1, "the board"), _m(2, "Acme"), _m(3, "acme")])

    exact_string_match(state)

    assert state.find(0) == state.find(2) == state.find(3)
    assert state.find(1) != state.find(0)


# --------------------------------------------------------------------------------------------------------------------
# AC5: Relaxed Exact String Match
# --------------------------------------------------------------------------------------------------------------------


def test_relaxed_match_strips_a_relative_clause():
    state = _state(_build([_relcl("man", "left", "smiled"), _det_noun("The", "man", "waved")], noun_chunks=[(0, 4)]))

    relaxed_exact_string_match(state)

    assert _same(state, (0, 4), (6, 8))


def test_relaxed_match_strips_a_prepositional_phrase():
    state = _state(
        _build([_pp("president", "France", "spoke"), _det_noun("The", "president", "smiled")], noun_chunks=[(0, 4)])
    )

    relaxed_exact_string_match(state)

    assert _same(state, (0, 4), (6, 8))


def test_relaxed_match_merges_two_post_modified_mentions_with_the_same_core():
    state = _state(
        _build(
            [_relcl("man", "left", "smiled"), _relcl("man", "stayed", "waved")],
            noun_chunks=[(0, 4), (6, 10)],
        )
    )

    relaxed_exact_string_match(state)

    assert _same(state, (0, 4), (6, 10))


def test_relaxed_match_does_not_merge_different_heads():
    state = _state(
        _build(
            [_pp("president", "France", "spoke"), _pp("king", "France", "smiled")],
            noun_chunks=[(0, 4), (6, 10)],
        )
    )

    relaxed_exact_string_match(state)

    assert not _same(state, (0, 4), (6, 10))


def test_relaxed_match_does_not_merge_a_different_head_after_stripping():
    state = _state(_build([_relcl("man", "left", "smiled"), _det_noun("The", "boy", "waved")], noun_chunks=[(0, 4)]))

    relaxed_exact_string_match(state)

    assert not _same(state, (0, 4), (6, 8))


def test_relaxed_match_keeps_pre_head_modifiers():
    old_man = [
        Tok("The", "DET", "DT", "det", 2),
        Tok("old", "ADJ", "JJ", "amod", 2),
        Tok("man", "NOUN", "NN", "nsubj", 3),
        Tok("smiled", "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", 3),
    ]
    state = _state(_build([old_man, _det_noun("The", "man", "waved")]))

    relaxed_exact_string_match(state)

    assert not _same(state, (0, 3), (5, 7))


def test_relaxed_match_never_merges_pronouns():
    state = _state(_build([_pronoun_sentence("It", "fell"), _pronoun_sentence("It", "broke")]))

    relaxed_exact_string_match(state)

    assert not _same(state, (0, 1), (3, 4))


def test_sieves_run_in_sequence_on_one_state():
    doc = _build(
        [
            _relcl("man", "left", "smiled"),
            _det_noun("The", "man", "waved"),
            _det_noun("The", "man", "laughed"),
        ],
        noun_chunks=[(0, 4)],
    )
    state = _state(doc)

    exact_string_match(state)
    assert _same(state, (6, 8), (10, 12))
    assert not _same(state, (0, 4), (6, 8))

    relaxed_exact_string_match(state)
    assert _same(state, (0, 4), (6, 8))
    assert _same(state, (0, 4), (10, 12))
