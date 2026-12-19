"""Story 112: the Stanford Strict Head Match, Proper Head Noun Match and Relaxed Head Match sieves.

``strict_head_match``, ``proper_head_noun_match`` and ``relaxed_head_match`` each take a ``CorefState`` and merge
clusters in place. They share the ``modifiers_compatible(anaphor, antecedent_cluster)`` guard, which rejects
conflicting numeric, directional, geographic and proper-name pre-head modifiers (``North Korea`` vs ``South Korea``).
Only the earliest mention of each cluster acts as an anaphor. Its candidate antecedents are the earlier mentions of the
same sentence (left to right), then those of the previous sentences, closest sentence first. The first compatible
cluster wins. Pronouns are never anaphors or antecedents, and every merge goes through ``CorefState``.

Documents are hand-built (no spaCy model, no ``coref.pt``) and the gender lexicon is a tiny in-memory one.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest

from lang3s.nlp.pipeline.coref import mention_gender as _mention_gender
from lang3s.nlp.pipeline.coref.gender_lexicon import GenderLexicon
from lang3s.nlp.pipeline.coref.sieve_head_match import (
    modifiers_compatible,
    proper_head_noun_match,
    relaxed_head_match,
    strict_head_match,
)
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention, extract_sieve_mentions
from lang3s.nlp.pipeline.coref.sieve_state import CorefState
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

Sieve = Callable[[CorefState], None]
Span = tuple[int, int]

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
        document_id="doc-sieve-head-match",
        document_title="Sieve head match",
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


@dataclass(frozen=True)
class W:
    """A word of a noun phrase: its text, coarse POS, optional entity label and extra token metadata."""

    text: str
    pos: str = "NOUN"
    ent: str | None = None
    meta: tuple[tuple[str, Any], ...] = ()


TAGS = {"DET": "DT", "PROPN": "NNP", "NOUN": "NN", "ADJ": "JJ", "NUM": "CD", "PRON": "PRP"}
MODIFIER_DEPS = {"DET": "det", "ADJ": "amod", "NUM": "nummod"}


def _det(text: str = "the") -> W:
    return W(text, "DET")


def _adj(text: str, **meta: Any) -> W:
    return W(text, "ADJ", meta=tuple(meta.items()))


def _propn(text: str, ent: str | None = None) -> W:
    return W(text, "PROPN", ent)


def _np(words: Sequence[W], *, at: int, head: int, dep: str) -> list[Tok]:
    """``words`` placed at sentence-local index ``at``; modifiers attach to the last word, which goes to ``head``."""
    last = at + len(words) - 1
    toks: list[Tok] = []
    for i, w in enumerate(words):
        meta: dict[str, Any] = dict(w.meta)
        if w.ent is not None:
            meta[Metadata.ENT_TYPE] = w.ent
        if at + i == last:
            toks.append(Tok(w.text, w.pos, TAGS[w.pos], dep, head, meta))
        else:
            toks.append(Tok(w.text, w.pos, TAGS[w.pos], MODIFIER_DEPS.get(w.pos, "compound"), last, meta))
    return toks


def _intrans(subject: Sequence[W], verb: str = "spoke") -> list[Tok]:
    """``<subject> <verb> .``"""
    n = len(subject)
    return [
        *_np(subject, at=0, head=n, dep="nsubj"),
        Tok(verb, "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", n),
    ]


def _trans(subject: Sequence[W], obj: Sequence[W], verb: str = "sued") -> list[Tok]:
    """``<subject> <verb> <obj> .``"""
    n = len(subject)
    return [
        *_np(subject, at=0, head=n, dep="nsubj"),
        Tok(verb, "VERB", "VBD", "ROOT"),
        *_np(obj, at=n + 1, head=n, dep="dobj"),
        Tok(".", "PUNCT", ".", "punct", n),
    ]


def _pronoun(text: str = "It", verb: str = "grew") -> list[Tok]:
    return [Tok(text, "PRON", "PRP", "nsubj", 1), Tok(verb, "VERB", "VBD", "ROOT"), Tok(".", "PUNCT", ".", "punct", 1)]


def _entity_runs(sentences: list[list[Tok]]) -> list[tuple[int, int, str]]:
    """Entities for every maximal run of tokens in one sentence carrying the same ``ENT_TYPE``."""
    runs: list[tuple[int, int, str]] = []
    offset = 0
    for sent in sentences:
        current: tuple[int, str] | None = None
        for local, tok in enumerate([*sent, None]):
            label = tok.meta.get(Metadata.ENT_TYPE) if tok is not None else None
            if current is not None and label != current[1]:
                runs.append((offset + current[0], offset + local, current[1]))
                current = None
            if label is not None and current is None:
                current = (local, label)
        offset += len(sent)
    return runs


NOMINAL_DEPS = frozenset({"nsubj", "dobj", "pobj"})


def _chunks(sentences: list[list[Tok]]) -> list[Span]:
    """A noun chunk for every nominal argument, spanning the modifiers directly before it."""
    chunks: list[Span] = []
    offset = 0
    for sent in sentences:
        for local, tok in enumerate(sent):
            if tok.dep not in NOMINAL_DEPS or tok.pos == "PRON":
                continue
            start = local
            while start > 0 and sent[start - 1].head == local:
                start -= 1
            chunks.append((offset + start, offset + local + 1))
        offset += len(sent)
    return chunks


def _doc(*sentences: list[Tok], extra_chunks: Sequence[Span] = ()) -> Document:
    """A document with entities for every ``ENT_TYPE`` run and noun chunks for every nominal argument."""
    sents = list(sentences)
    return _build(sents, entities=_entity_runs(sents), noun_chunks=[*_chunks(sents), *extra_chunks])


# Tokens only hold a weak reference to their Document, so keep every built document alive for the whole test.
_LIVE_DOCUMENTS: list[Document] = []


def _state(doc: Document) -> CorefState:
    _LIVE_DOCUMENTS.append(doc)
    return CorefState(extract_sieve_mentions(doc))


def _with_attrs(doc: Document, overrides: dict[Span, dict[str, Any]]) -> CorefState:
    """A state over ``doc``'s mentions, with the attributes of the mentions at the given spans replaced."""
    _LIVE_DOCUMENTS.append(doc)
    mentions = [
        dataclasses.replace(m, **{k: frozenset(v) for k, v in overrides.get((m.start, m.end), {}).items()})
        for m in extract_sieve_mentions(doc)
    ]
    return CorefState(mentions)


def _mention(state: CorefState, span: Span) -> SieveMention:
    matches = [m for m in state.mentions if (m.start, m.end) == span]
    assert len(matches) == 1, (
        f"expected one mention at {span}, got {[(m.start, m.end, m.text) for m in state.mentions]}"
    )
    return matches[0]


def _same(state: CorefState, a: Span, b: Span) -> bool:
    return state.find(_mention(state, a).index) == state.find(_mention(state, b).index)


def _snapshot(state: CorefState) -> list[tuple[Any, ...]]:
    return [
        (tuple(m.index for m in c.mentions), c.genders, c.numbers, c.animacies, c.ner_types) for c in state.clusters()
    ]


def _pair_doc(antecedent: Sequence[W], anaphor: Sequence[W]) -> tuple[Document, Span, Span]:
    """``<antecedent> spoke . <anaphor> smiled .``: returns the document and both noun phrase spans."""
    a = len(antecedent)
    doc = _doc(_intrans(antecedent, "spoke"), _intrans(anaphor, "smiled"))
    return doc, (0, a), (a + 2, a + 2 + len(anaphor))


def _pair(antecedent: Sequence[W], anaphor: Sequence[W]) -> tuple[CorefState, Span, Span]:
    doc, first, second = _pair_doc(antecedent, anaphor)
    return _state(doc), first, second


@pytest.fixture(autouse=True)
def lexicon(monkeypatch: pytest.MonkeyPatch) -> Iterator[GenderLexicon]:
    """An empty in-memory lexicon so the bundled data is never read and genders never block a merge."""
    lex = GenderLexicon(data={"given_names": {}, "heads": {}, "phrases": {}}, person_nouns=(), group_nouns=())
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    yield lex
    _LIVE_DOCUMENTS.clear()


ALL_SIEVES: list[Sieve] = [strict_head_match, proper_head_noun_match, relaxed_head_match]
SIEVE_IDS = ["strict", "proper", "relaxed"]

# Reusable noun phrases
THE_BANK = [_det("The"), W("bank")]
THE_NEW_BANK = [_det("The"), _adj("new"), W("bank")]
SENATOR_BARACK_OBAMA = [_propn("Senator", "PERSON"), _propn("Barack", "PERSON"), _propn("Obama", "PERSON")]
OBAMA = [_propn("Obama", "PERSON")]
ELIOT_SPITZER = [_propn("Eliot", "PERSON"), _propn("Spitzer", "PERSON")]
MR_SPITZER = [_propn("Mr.", "PERSON"), _propn("Spitzer", "PERSON")]
BERNIE_SANDERS = [_propn("Bernie", "PERSON"), _propn("Sanders", "PERSON")]
SANDERS = [_propn("Sanders", "PERSON")]
SILICON_VALLEY_BANK = [_propn("Silicon", "ORG"), _propn("Valley", "ORG"), _propn("Bank", "ORG")]
FORD_MOTOR_COMPANY = [_propn("Ford", "ORG"), _propn("Motor", "ORG"), _propn("Company", "ORG")]
NORTH_KOREA = [_propn("North", "GPE"), _propn("Korea", "GPE")]
SOUTH_KOREA = [_propn("South", "GPE"), _propn("Korea", "GPE")]
KOREA = [_propn("Korea", "GPE")]
FIRST_NATIONAL_BANK = [_propn("First", "ORG"), _propn("National", "ORG"), _propn("Bank", "ORG")]
SECOND_NATIONAL_BANK = [_propn("Second", "ORG"), _propn("National", "ORG"), _propn("Bank", "ORG")]
NATIONAL_BANK = [_propn("National", "ORG"), _propn("Bank", "ORG")]
JOHN_SMITH = [_propn("John", "PERSON"), _propn("Smith", "PERSON")]
JANE_SMITH = [_propn("Jane", "PERSON"), _propn("Smith", "PERSON")]
THE_TEXAS_OFFICE = [_det(), _propn("Texas", "GPE"), W("office")]
THE_OHIO_OFFICE = [_det(), _propn("Ohio", "GPE"), W("office")]


# --------------------------------------------------------------------------------------------------------------------
# AC1: Strict Head Match
# --------------------------------------------------------------------------------------------------------------------


def test_strict_merges_a_shortened_common_noun_phrase_across_sentences():
    """``The new bank spoke . The bank smiled .``"""
    state, first, second = _pair(THE_NEW_BANK, THE_BANK)

    strict_head_match(state)

    assert _same(state, first, second)


def test_strict_merges_a_shortened_proper_name():
    state, first, second = _pair(BERNIE_SANDERS, SANDERS)

    strict_head_match(state)

    assert _same(state, first, second)


def test_strict_does_not_merge_when_the_anaphor_adds_a_content_word():
    """``The bank spoke . The new bank smiled .``: ``new`` does not appear in the earlier cluster."""
    state, first, second = _pair(THE_BANK, THE_NEW_BANK)
    before = _snapshot(state)

    strict_head_match(state)

    assert not _same(state, first, second)
    assert _snapshot(state) == before


def test_strict_ignores_determiners_when_checking_word_inclusion():
    """``The bank spoke . That bank smiled .``: ``That`` is a function word, not a content word."""
    state, first, second = _pair(THE_BANK, [_det("That"), W("bank")])

    strict_head_match(state)

    assert _same(state, first, second)


def test_strict_ignores_flagged_stopwords_when_checking_word_inclusion():
    """``The bank spoke . The same bank smiled .``: ``same`` is an adjective flagged as a stopword."""
    state, first, second = _pair(THE_BANK, [_det(), _adj("same", **{Metadata.IS_STOPWORD: True}), W("bank")])

    strict_head_match(state)

    assert _same(state, first, second)


def test_strict_requires_the_anaphor_head_to_match_a_mention_head():
    """``The bank spoke . The bank manager smiled .``: the anaphor's head is ``manager``, not ``bank``."""
    state, first, second = _pair(THE_BANK, [_det(), W("bank"), W("manager")])

    strict_head_match(state)

    assert not _same(state, first, second)


def test_strict_does_not_merge_different_heads_sharing_modifiers():
    state, first, second = _pair(THE_NEW_BANK, [_det("The"), _adj("new"), W("lender")])

    strict_head_match(state)

    assert not _same(state, first, second)


def test_strict_matches_any_mention_head_and_words_across_the_whole_cluster():
    """``The company grew . The old firm hired . The old company expanded .``

    With the first two premerged, ``The old company`` matches ``company`` (the head of the cluster's first mention)
    and its words ``old`` and ``company`` are spread over two different mentions of that cluster.
    """
    doc = _doc(
        _intrans([_det("The"), W("company")], "grew"),
        _intrans([_det("The"), _adj("old"), W("firm")], "hired"),
        _intrans([_det("The"), _adj("old"), W("company")], "expanded"),
    )
    state = _state(doc)
    assert state.merge(_mention(state, (0, 2)).index, _mention(state, (4, 7)).index)

    strict_head_match(state)

    assert _same(state, (9, 12), (0, 2))
    assert _same(state, (9, 12), (4, 7))


def test_strict_does_not_merge_when_words_are_only_spread_over_separate_clusters():
    """Same document without the premerge: neither earlier mention alone licenses ``The old company``."""
    state = _state(
        _doc(
            _intrans([_det("The"), W("company")], "grew"),
            _intrans([_det("The"), _adj("old"), W("firm")], "hired"),
            _intrans([_det("The"), _adj("old"), W("company")], "expanded"),
        )
    )

    strict_head_match(state)

    assert len(state.clusters()) == 3


def _bank_lobby_doc() -> Document:
    """``The bank spoke . The bank 's lobby smiled .``: ``The bank`` (0, 2), outer (4, 8), possessor (4, 6)."""
    second = [
        Tok("The", "DET", "DT", "det", 1),
        Tok("bank", "NOUN", "NN", "poss", 3),
        Tok("'s", "PART", "POS", "case", 1),
        Tok("lobby", "NOUN", "NN", "nsubj", 4),
        Tok("smiled", "VERB", "VBD", "ROOT"),
        Tok(".", "PUNCT", ".", "punct", 4),
    ]
    return _build([_intrans(THE_BANK, "spoke"), second], noun_chunks=[(0, 2), (4, 8)])


def test_strict_never_merges_a_mention_into_a_cluster_that_contains_it():
    """i-within-i: with ``The bank`` premerged into ``The bank 's lobby``, the possessor ``The bank`` stays apart."""
    doc = _bank_lobby_doc()
    state = _state(doc)
    assert state.merge(_mention(state, (0, 2)).index, _mention(state, (4, 8)).index)
    before = _snapshot(state)

    strict_head_match(state)

    assert not _same(state, (4, 6), (4, 8))
    assert _snapshot(state) == before


@pytest.mark.parametrize("sieve", ALL_SIEVES, ids=SIEVE_IDS)
def test_head_match_sieves_never_merge_pronouns(sieve: Sieve):
    """``It grew . It shrank .``: identical pronoun heads are not a head match."""
    state = _state(_doc(_pronoun("It", "grew"), _pronoun("It", "shrank")))
    before = _snapshot(state)

    sieve(state)

    assert _snapshot(state) == before


def test_strict_does_not_link_a_noun_phrase_to_a_pronoun():
    """``It spoke . The it smiled .`` would share the head ``it``; pronouns are never antecedents."""
    doc = _doc(_pronoun("It", "spoke"), _intrans([_det("The"), W("it")], "smiled"))
    state = _state(doc)

    strict_head_match(state)

    assert not _same(state, (0, 1), (3, 5))


# --------------------------------------------------------------------------------------------------------------------
# AC2: the shared compatible-modifiers guard
# --------------------------------------------------------------------------------------------------------------------


def _guard(antecedent: Sequence[W], anaphor: Sequence[W]) -> bool:
    state, first, second = _pair(antecedent, anaphor)
    return modifiers_compatible(_mention(state, second), state.cluster_of(_mention(state, first).index))


THE_2019_BUDGET = [_det(), W("2019", "NUM"), W("budget")]
THE_2020_BUDGET = [_det(), W("2020", "NUM"), W("budget")]

CONFLICTS: dict[str, tuple[list[W], list[W]]] = {
    "directional-proper": (NORTH_KOREA, SOUTH_KOREA),
    "directional-adjective": ([_det(), _adj("northern"), W("route")], [_det(), _adj("southern"), W("route")]),
    "directional-upper-lower": ([_det(), _adj("upper"), W("house")], [_det(), _adj("lower"), W("house")]),
    "numeric-ordinal-name": (FIRST_NATIONAL_BANK, SECOND_NATIONAL_BANK),
    "numeric-ordinal-word": ([_det(), _adj("third"), W("quarter")], [_det(), _adj("fourth"), W("quarter")]),
    "numeric-ordinal-digits": ([_det(), _adj("1st"), W("battalion")], [_det(), _adj("2nd"), W("battalion")]),
    "numeric-cardinal": (THE_2019_BUDGET, THE_2020_BUDGET),
    "geographic": (THE_TEXAS_OFFICE, THE_OHIO_OFFICE),
    "proper-name": (JOHN_SMITH, JANE_SMITH),
}

COMPATIBLE: dict[str, tuple[list[W], list[W]]] = {
    "bare-surname-after-titled-name": (SENATOR_BARACK_OBAMA, OBAMA),
    "full-name-after-surname": (OBAMA, SENATOR_BARACK_OBAMA),
    "honorific-is-not-a-name": (ELIOT_SPITZER, MR_SPITZER),
    "subset-of-proper-modifiers": (FIRST_NATIONAL_BANK, NATIONAL_BANK),
    "no-anaphor-modifiers": (NORTH_KOREA, KOREA),
    "same-direction": ([_det(), _adj("northern"), W("route")], [_det(), _adj("northern"), W("route")]),
    "same-number": (THE_2019_BUDGET, THE_2019_BUDGET),
    "common-noun-after-name": (SILICON_VALLEY_BANK, [_det(), W("bank")]),
    "unclassified-adjectives": ([_det(), _adj("old"), W("bank")], [_det(), _adj("new"), W("bank")]),
    "different-categories": ([_det(), _adj("northern"), W("route")], [_det(), W("2019", "NUM"), W("route")]),
}


@pytest.mark.parametrize("antecedent, anaphor", list(CONFLICTS.values()), ids=list(CONFLICTS))
def test_guard_rejects_conflicting_modifiers(antecedent: list[W], anaphor: list[W]):
    assert _guard(antecedent, anaphor) is False


@pytest.mark.parametrize("antecedent, anaphor", list(COMPATIBLE.values()), ids=list(COMPATIBLE))
def test_guard_accepts_compatible_modifiers(antecedent: list[W], anaphor: list[W]):
    assert _guard(antecedent, anaphor) is True


def test_guard_compares_against_the_modifiers_of_the_whole_cluster():
    """``North Korea spoke . Korea smiled . South Korea waved .``: the cluster {North Korea, Korea} has ``North``."""
    doc = _doc(_intrans(NORTH_KOREA, "spoke"), _intrans(KOREA, "smiled"), _intrans(SOUTH_KOREA, "waved"))
    state = _state(doc)
    assert state.merge(_mention(state, (0, 2)).index, _mention(state, (4, 5)).index)
    cluster = state.cluster_of(_mention(state, (4, 5)).index)

    assert modifiers_compatible(_mention(state, (7, 9)), cluster) is False


# Multi-sentence negative traps: no head-match sieve may merge these pairs
TRAPS: dict[str, tuple[list[W], list[W]]] = {
    "north-vs-south-korea": (NORTH_KOREA, SOUTH_KOREA),
    "first-vs-second-national-bank": (FIRST_NATIONAL_BANK, SECOND_NATIONAL_BANK),
    "john-vs-jane-smith": (JOHN_SMITH, JANE_SMITH),
    "texas-vs-ohio-office": (THE_TEXAS_OFFICE, THE_OHIO_OFFICE),
    "2019-vs-2020-budget": (THE_2019_BUDGET, THE_2020_BUDGET),
    "flight-numbers": (
        [_propn("Flight", "ORG"), W("370", "NUM", "ORG"), _propn("Airlines", "ORG")],
        [_propn("Flight", "ORG"), W("17", "NUM", "ORG"), _propn("Airlines", "ORG")],
    ),
}


@pytest.mark.parametrize("sieve", ALL_SIEVES, ids=SIEVE_IDS)
@pytest.mark.parametrize("antecedent, anaphor", list(TRAPS.values()), ids=list(TRAPS))
def test_head_match_sieves_do_not_merge_modifier_conflict_traps(sieve: Sieve, antecedent: list[W], anaphor: list[W]):
    state, first, second = _pair(antecedent, anaphor)
    before = _snapshot(state)

    sieve(state)

    assert not _same(state, first, second)
    assert _snapshot(state) == before


def test_trap_survives_an_intervening_compatible_sentence():
    """``North Korea spoke . Korea smiled . South Korea waved .``: ``Korea`` joins North Korea, South Korea does not."""
    doc = _doc(_intrans(NORTH_KOREA, "spoke"), _intrans(KOREA, "smiled"), _intrans(SOUTH_KOREA, "waved"))
    state = _state(doc)

    proper_head_noun_match(state)

    assert _same(state, (0, 2), (4, 5))
    assert not _same(state, (0, 2), (7, 9))


# --------------------------------------------------------------------------------------------------------------------
# AC3: Proper Head Noun Match
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "antecedent, anaphor",
    [(SENATOR_BARACK_OBAMA, OBAMA), (ELIOT_SPITZER, MR_SPITZER), (OBAMA, SENATOR_BARACK_OBAMA)],
    ids=["senator-barack-obama/obama", "eliot-spitzer/mr-spitzer", "obama/senator-barack-obama"],
)
def test_proper_head_noun_merges_proper_names_sharing_a_head(antecedent: list[W], anaphor: list[W]):
    state, first, second = _pair(antecedent, anaphor)

    proper_head_noun_match(state)

    assert _same(state, first, second)


def test_proper_head_noun_merges_when_one_side_has_no_entity_type():
    """``Eliot Spitzer spoke . Spitzer smiled .`` where the second ``Spitzer`` was not tagged by NER."""
    state, first, second = _pair(ELIOT_SPITZER, [_propn("Spitzer")])

    proper_head_noun_match(state)

    assert _same(state, first, second)


def test_proper_head_noun_is_blocked_by_an_entity_type_clash():
    """``Jordan spoke . Jordan smiled .`` with a PERSON and then a GPE ``Jordan``."""
    state, first, second = _pair([_propn("Jordan", "PERSON")], [_propn("Jordan", "GPE")])
    before = _snapshot(state)

    proper_head_noun_match(state)

    assert not _same(state, first, second)
    assert _snapshot(state) == before


def test_proper_head_noun_requires_the_same_head_word():
    state, first, second = _pair(ELIOT_SPITZER, [_propn("Eliot", "PERSON"), _propn("Ness", "PERSON")])

    proper_head_noun_match(state)

    assert not _same(state, first, second)


def test_proper_head_noun_ignores_common_nouns():
    """``The new bank spoke . The bank smiled .`` is a strict head match, not a proper head noun match."""
    state, first, second = _pair(THE_NEW_BANK, THE_BANK)

    proper_head_noun_match(state)

    assert not _same(state, first, second)


def test_proper_head_noun_requires_both_mentions_to_be_proper():
    """``Silicon Valley Bank spoke . The bank smiled .``: ``bank`` is a common noun."""
    state, first, second = _pair(SILICON_VALLEY_BANK, THE_BANK)

    proper_head_noun_match(state)

    assert not _same(state, first, second)


def test_proper_head_noun_is_blocked_by_conflicting_first_names():
    state, first, second = _pair(JOHN_SMITH, JANE_SMITH)

    proper_head_noun_match(state)

    assert not _same(state, first, second)


# --------------------------------------------------------------------------------------------------------------------
# AC4: Relaxed Head Match
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "antecedent, anaphor",
    [(SILICON_VALLEY_BANK, THE_BANK), (BERNIE_SANDERS, SANDERS), (FORD_MOTOR_COMPANY, [_propn("Ford", "ORG")])],
    ids=["silicon-valley-bank/the-bank", "bernie-sanders/sanders", "ford-motor-company/ford"],
)
def test_relaxed_merges_a_head_found_inside_a_typed_cluster(antecedent: list[W], anaphor: list[W]):
    state, first, second = _pair(antecedent, anaphor)

    relaxed_head_match(state)

    assert _same(state, first, second)


def test_relaxed_matches_a_head_that_is_not_the_antecedent_head():
    """``Ford Motor Company`` is headed by ``Company``, so only the relaxed sieve links ``Ford`` to it."""
    state, first, second = _pair(FORD_MOTOR_COMPANY, [_propn("Ford", "ORG")])

    strict_head_match(state)
    proper_head_noun_match(state)
    assert not _same(state, first, second)

    relaxed_head_match(state)
    assert _same(state, first, second)


def test_relaxed_requires_the_antecedent_cluster_to_have_an_entity_type():
    """``The new bank spoke . The bank smiled .`` has no NER types, so the relaxed sieve leaves it alone."""
    state, first, second = _pair(THE_NEW_BANK, THE_BANK)
    before = _snapshot(state)

    relaxed_head_match(state)

    assert not _same(state, first, second)
    assert _snapshot(state) == before


def test_relaxed_is_blocked_by_mismatched_entity_types():
    """``Ford Motor Company`` (ORG) and a PERSON ``Ford``."""
    state, first, second = _pair(FORD_MOTOR_COMPANY, [_propn("Ford", "PERSON")])

    relaxed_head_match(state)

    assert not _same(state, first, second)


def test_relaxed_requires_word_inclusion():
    """``The regional bank`` adds ``regional``, which never appears in ``Silicon Valley Bank``."""
    state, first, second = _pair(SILICON_VALLEY_BANK, [_det("The"), _adj("regional"), W("bank")])

    relaxed_head_match(state)

    assert not _same(state, first, second)


def test_relaxed_requires_the_head_to_appear_in_the_cluster_text():
    state, first, second = _pair(SILICON_VALLEY_BANK, [_det("The"), W("lender")])

    relaxed_head_match(state)

    assert not _same(state, first, second)


# --------------------------------------------------------------------------------------------------------------------
# AC5: candidate traversal order
# --------------------------------------------------------------------------------------------------------------------

# One noun phrase per sieve that the sieve links to an identical earlier copy
ORDER_CASES: list[tuple[Sieve, list[W]]] = [
    (strict_head_match, THE_BANK),
    (proper_head_noun_match, [_propn("Obama", "PERSON")]),
    (relaxed_head_match, [_propn("Acme", "ORG")]),
]


@pytest.mark.parametrize("sieve, np", ORDER_CASES, ids=SIEVE_IDS)
def test_closest_preceding_sentence_is_checked_first(sieve: Sieve, np: list[W]):
    """``X spoke . X smiled . X waved .``: the first two clash on gender, so the ungendered third picks the closest."""
    n = len(np)
    doc = _doc(_intrans(np, "spoke"), _intrans(np, "smiled"), _intrans(np, "waved"))
    first, second, third = (0, n), (n + 2, 2 * n + 2), (2 * n + 4, 3 * n + 4)
    state = _with_attrs(doc, {first: {"genders": {"Masc"}}, second: {"genders": {"Fem"}}, third: {"genders": set()}})

    sieve(state)

    assert not _same(state, first, second)
    assert _same(state, third, second)
    assert not _same(state, third, first)


@pytest.mark.parametrize("sieve, np", ORDER_CASES, ids=SIEVE_IDS)
def test_candidates_in_a_sentence_are_checked_left_to_right(sieve: Sieve, np: list[W]):
    """``X sued X . X smiled .``: subject and object clash on gender, so the anaphor picks the leftmost one."""
    n = len(np)
    doc = _doc(_trans(np, np, "sued"), _intrans(np, "smiled"))
    subject, obj, anaphor = (0, n), (n + 1, 2 * n + 1), (2 * n + 2, 3 * n + 2)
    state = _with_attrs(doc, {subject: {"genders": {"Masc"}}, obj: {"genders": {"Fem"}}, anaphor: {"genders": set()}})

    sieve(state)

    assert not _same(state, subject, obj)
    assert _same(state, anaphor, subject)
    assert not _same(state, anaphor, obj)


@pytest.mark.parametrize("sieve, np", ORDER_CASES, ids=SIEVE_IDS)
def test_same_sentence_candidates_are_checked_before_previous_sentences(sieve: Sieve, np: list[W]):
    """``X spoke . X sued X .``: the object joins its own sentence's subject, not the previous sentence."""
    n = len(np)
    doc = _doc(_intrans(np, "spoke"), _trans(np, np, "sued"))
    earlier, subject, obj = (0, n), (n + 2, 2 * n + 2), (2 * n + 3, 3 * n + 3)
    state = _with_attrs(doc, {earlier: {"genders": {"Masc"}}, subject: {"genders": {"Fem"}}, obj: {"genders": set()}})

    sieve(state)

    assert not _same(state, earlier, subject)
    assert _same(state, obj, subject)
    assert not _same(state, obj, earlier)


@pytest.mark.parametrize("sieve, np", ORDER_CASES, ids=SIEVE_IDS)
def test_unblocked_copies_collapse_into_one_cluster(sieve: Sieve, np: list[W]):
    """Without clashes every copy of ``X`` across three sentences ends up in a single cluster."""
    state = _state(_doc(_intrans(np, "spoke"), _intrans(np, "smiled"), _intrans(np, "waved")))

    sieve(state)

    assert len([c for c in state.clusters() if not c.mentions[0].is_pronoun]) == 1


# --------------------------------------------------------------------------------------------------------------------
# Review follow-ups: strict i-within-i, fallback past a clashing candidate, whole-cluster candidates
# --------------------------------------------------------------------------------------------------------------------


def _with_nested_head(doc: Document, outer: Span) -> tuple[CorefState, SieveMention, SieveMention]:
    """A state over ``doc``'s mentions plus a nested one-token mention on ``outer``'s head (same head token).

    Mention extraction collapses same-head spans, so the nested mention is built by hand and placed right after the
    outer one in mention order.
    """
    _LIVE_DOCUMENTS.append(doc)
    mentions = list(extract_sieve_mentions(doc))
    pos = next(i for i, m in enumerate(mentions) if (m.start, m.end) == outer)
    big = mentions[pos]
    assert big.head is not None
    nested = dataclasses.replace(big, start=big.head.start, end=big.head.start + 1, text=big.head.content)
    mentions.insert(pos + 1, nested)
    renumbered = [dataclasses.replace(m, index=i) for i, m in enumerate(mentions)]
    return CorefState(renumbered), renumbered[pos], renumbered[pos + 1]


def test_strict_does_not_merge_a_mention_with_a_same_head_mention_nested_inside_it():
    """AC1 i-within-i: ``The bank`` (0, 2) and the nested ``bank`` (1, 2) share their head but stay apart."""
    state, outer, nested = _with_nested_head(_doc(_intrans(THE_BANK, "spoke")), (0, 2))
    assert outer.head is not None and nested.head is not None and outer.head.start == nested.head.start
    before = _snapshot(state)

    strict_head_match(state)

    assert state.find(outer.index) != state.find(nested.index)
    assert _snapshot(state) == before


def test_strict_does_not_merge_a_nested_same_head_mention_into_a_cluster_holding_its_container():
    """AC1 i-within-i: ``The bank spoke . The bank smiled .`` with a nested ``bank`` inside the second ``The bank``.

    The second ``The bank`` joins the first; the nested ``bank`` must not join that cluster, which contains it.
    """
    doc = _doc(_intrans(THE_BANK, "spoke"), _intrans(THE_BANK, "smiled"))
    state, outer, nested = _with_nested_head(doc, (4, 6))
    first = _mention(state, (0, 2))

    strict_head_match(state)

    assert state.find(outer.index) == state.find(first.index)
    assert state.find(nested.index) != state.find(outer.index)


def test_coref_state_still_allows_merging_a_same_head_nested_pair():
    """The same-head nesting exception (role appositives) stays in ``CorefState``; only the strict sieve refuses it."""
    state, outer, nested = _with_nested_head(_doc(_intrans(THE_BANK, "spoke")), (0, 2))

    assert state.can_merge(outer.index, nested.index)


@pytest.mark.parametrize("attr, values", [("genders", ("Masc", "Fem")), ("numbers", ("Sing", "Plur"))])
@pytest.mark.parametrize("sieve, np", ORDER_CASES, ids=SIEVE_IDS)
def test_a_farther_candidate_wins_when_the_closest_clashes_with_the_anaphor(
    sieve: Sieve, np: list[W], attr: str, values: tuple[str, str]
):
    """``X spoke . X smiled . X waved .``: the anaphor clashes with the closest match, so it falls back to the first."""
    n = len(np)
    doc = _doc(_intrans(np, "spoke"), _intrans(np, "smiled"), _intrans(np, "waved"))
    first, second, third = (0, n), (n + 2, 2 * n + 2), (2 * n + 4, 3 * n + 4)
    keep, other = values
    state = _with_attrs(doc, {first: {attr: {keep}}, second: {attr: {other}}, third: {attr: {keep}}})

    sieve(state)

    assert not _same(state, first, second)
    assert not _same(state, third, second)
    assert _same(state, third, first)


THE_FIRM = [_det("The"), W("firm")]
# Unknown agreement attributes, so ``The firm`` may be premerged with any ``X`` (including a person)
NO_AGREEMENT: dict[str, Any] = {"genders": set(), "numbers": set(), "animacies": set()}


@pytest.mark.parametrize("sieve, np", ORDER_CASES, ids=SIEVE_IDS)
def test_a_cluster_matching_only_through_a_later_mention_is_still_a_candidate(sieve: Sieve, np: list[W]):
    """``The firm spoke . X smiled . X waved .`` with ``The firm`` premerged with the last ``X``.

    The cluster's only earlier mention (``The firm``) does not match the anaphor, but its later ``X`` does, so the
    middle ``X`` joins the whole cluster.
    """
    n = len(np)
    doc = _doc(_intrans(THE_FIRM, "spoke"), _intrans(np, "smiled"), _intrans(np, "waved"))
    firm, middle, last = (0, 2), (4, 4 + n), (n + 6, 2 * n + 6)
    state = _with_attrs(doc, {firm: NO_AGREEMENT})
    assert state.merge(_mention(state, firm).index, _mention(state, last).index)

    sieve(state)

    assert _same(state, middle, firm)
    assert _same(state, middle, last)


@pytest.mark.parametrize("sieve, np", ORDER_CASES, ids=SIEVE_IDS)
def test_a_cluster_entirely_after_the_anaphor_is_never_a_candidate(sieve: Sieve, np: list[W]):
    """``X spoke . The firm smiled . X waved .`` with ``The firm`` premerged with the last ``X``.

    The first ``X`` matches only the cluster ``{The firm, X}``, whose mentions all follow it, so it is not linked. That
    cluster's earliest mention, ``The firm``, is its only anaphor and matches nothing, so nothing changes.
    """
    n = len(np)
    doc = _doc(_intrans(np, "spoke"), _intrans(THE_FIRM, "smiled"), _intrans(np, "waved"))
    early, firm, last = (0, n), (n + 2, n + 4), (n + 6, 2 * n + 6)
    state = _with_attrs(doc, {firm: NO_AGREEMENT})
    assert state.merge(_mention(state, firm).index, _mention(state, last).index)
    before = _snapshot(state)

    sieve(state)

    assert not _same(state, early, last)
    assert _snapshot(state) == before
