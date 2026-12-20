"""Story 111: the Stanford precise-constructs sieves.

``appositive_match``, ``predicate_nominative_match``, ``role_appositive_match``, ``acronym_match`` and ``demonym_match``
each take a ``CorefState`` and merge clusters in place. They only link structurally explicit aliases, and every merge
goes through ``CorefState`` so cluster clashes and i-within-i still block it.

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
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention, extract_sieve_mentions
from lang3s.nlp.pipeline.coref.sieve_precise import (
    acronym_match,
    appositive_match,
    demonym_match,
    predicate_nominative_match,
    role_appositive_match,
)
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
        document_id="doc-sieve-precise",
        document_title="Sieve precise constructs",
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
GPE = {Metadata.ENT_TYPE: "GPE"}
BE = {Metadata.LEMMA: "be"}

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


def _with_attrs(doc: Document, overrides: dict[tuple[int, int], dict[str, Any]]) -> CorefState:
    """A state over ``doc``'s mentions, with the attributes of the mentions at the given spans replaced."""
    _LIVE_DOCUMENTS.append(doc)
    mentions = [
        dataclasses.replace(m, **{k: frozenset(v) for k, v in overrides.get((m.start, m.end), {}).items()})
        for m in extract_sieve_mentions(doc)
    ]
    return CorefState(mentions)


def _snapshot(state: CorefState) -> list[tuple[Any, ...]]:
    return [
        (tuple(m.index for m in c.mentions), c.genders, c.numbers, c.animacies, c.ner_types) for c in state.clusters()
    ]


def _m(
    index: int, text: str, *, start: int | None = None, sentence_index: int | None = None, **attrs: Any
) -> SieveMention:
    """A directly built mention; spans default to ``[10 * index, ...)`` in sentence ``index``."""
    begin = 10 * index if start is None else start
    for key in ("genders", "numbers", "animacies", "ner_types", "persons", "speakers"):
        if key in attrs:
            attrs[key] = frozenset(attrs[key])
    return SieveMention(
        index=index,
        start=begin,
        end=begin + len(text.split()),
        sentence_index=index if sentence_index is None else sentence_index,
        text=text,
        **attrs,
    )


def _proper(index: int, text: str, **attrs: Any) -> SieveMention:
    return _m(index, text, is_proper=True, is_entity=True, **attrs)


@pytest.fixture(autouse=True)
def lexicon(monkeypatch: pytest.MonkeyPatch) -> Iterator[GenderLexicon]:
    """A tiny in-memory lexicon so the bundled data is never read."""
    lex = GenderLexicon(
        data={
            "given_names": {"john": [10, 0, 0, 0], "anna": [0, 10, 0, 0], "boris": [10, 0, 0, 0]},
            "heads": {
                "minister": [10, 10, 0, 0],
                "actress": [0, 10, 0, 0],
                "father": [10, 0, 0, 0],
                "sister": [0, 10, 0, 0],
                "leaders": [5, 5, 0, 20],
                "company": [0, 0, 10, 0],
            },
            "phrases": {},
        },
        person_nouns=("minister", "actress", "father", "sister", "leaders", "ceo"),
        group_nouns=(),
    )
    monkeypatch.setattr(_mention_gender, "get_gender_lexicon", lambda: lex)
    yield lex
    _LIVE_DOCUMENTS.clear()


# --------------------------------------------------------------------------------------------------------------------
# AC1: Appositive sieve
# --------------------------------------------------------------------------------------------------------------------


def _appositive(name: list[Tok], role: list[Tok], *, dep: str = "appos", verb: str = "resigned") -> list[Tok]:
    """``<name> , <role> , <verb> .``; ``role``'s last token attaches to ``name``'s last token with ``dep``.

    ``name`` and ``role`` are given with sentence-local heads relative to their own first token.
    """
    n = len(name)
    verb_at = n + 1 + len(role) + 1
    toks: list[Tok] = []
    for i, t in enumerate(name):
        toks.append(dataclasses.replace(t, head=verb_at if i == n - 1 else t.head))
    toks.append(Tok(",", "PUNCT", ",", "punct", n - 1))
    for i, t in enumerate(role):
        if i == len(role) - 1:
            toks.append(dataclasses.replace(t, dep=dep, head=n - 1))
        else:
            toks.append(dataclasses.replace(t, head=None if t.head is None else t.head + n + 1))
    toks.append(Tok(",", "PUNCT", ",", "punct", n - 1))
    toks.append(Tok(verb, "VERB", "VBD", "ROOT"))
    toks.append(Tok(".", "PUNCT", ".", "punct", verb_at))
    return toks


BORIS_JOHNSON = [
    Tok("Boris", "PROPN", "NNP", "compound", 1, PERSON),
    Tok("Johnson", "PROPN", "NNP", "nsubj", 0, PERSON),
]
JOHN_SMITH = [Tok("John", "PROPN", "NNP", "compound", 1, PERSON), Tok("Smith", "PROPN", "NNP", "nsubj", 0, PERSON)]
THE_PRIME_MINISTER = [
    Tok("the", "DET", "DT", "det", 2),
    Tok("prime", "ADJ", "JJ", "amod", 2),
    Tok("minister", "NOUN", "NN", "appos", 0),
]
THE_ACTRESS = [Tok("the", "DET", "DT", "det", 1), Tok("actress", "NOUN", "NN", "appos", 0)]


def _boris_appositive_doc(dep: str = "appos") -> Document:
    """``Boris Johnson , the prime minister , resigned .``: name (0, 2), role (3, 6)."""
    return _build(
        [_appositive(BORIS_JOHNSON, THE_PRIME_MINISTER, dep=dep)],
        entities=[(0, 2, "PERSON")],
        noun_chunks=[(0, 2), (3, 6)],
    )


def test_appositive_merges_an_appos_dependent():
    state = _state(_boris_appositive_doc("appos"))

    appositive_match(state)

    assert _same(state, (0, 2), (3, 6))


def test_appositive_merges_a_comma_delimited_np_without_an_appos_label():
    state = _state(_boris_appositive_doc("dep"))

    appositive_match(state)

    assert _same(state, (0, 2), (3, 6))


def _her_sister_anna_doc() -> Document:
    """``Her sister , Anna , smiled .``: ``Her`` (0, 1), ``Her sister`` (0, 2), ``Anna`` (3, 4)."""
    return _build(
        [
            [
                Tok("Her", "PRON", "PRP$", "poss", 1),
                Tok("sister", "NOUN", "NN", "nsubj", 5),
                Tok(",", "PUNCT", ",", "punct", 1),
                Tok("Anna", "PROPN", "NNP", "appos", 1, PERSON),
                Tok(",", "PUNCT", ",", "punct", 1),
                Tok("smiled", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 5),
            ]
        ],
        entities=[(3, 4, "PERSON")],
        noun_chunks=[(0, 2)],
    )


def test_appositive_merges_a_proper_name_appositive_after_a_common_noun():
    state = _state(_her_sister_anna_doc())

    appositive_match(state)

    assert _same(state, (0, 2), (3, 4))
    assert not _same(state, (0, 1), (3, 4))


def test_appositive_does_not_merge_a_subject_and_object():
    state = _state(
        _build(
            [
                [
                    *BORIS_JOHNSON[:1],
                    dataclasses.replace(BORIS_JOHNSON[1], head=2),
                    Tok("met", "VERB", "VBD", "ROOT"),
                    Tok("the", "DET", "DT", "det", 5),
                    Tok("prime", "ADJ", "JJ", "amod", 5),
                    Tok("minister", "NOUN", "NN", "dobj", 2),
                    Tok(".", "PUNCT", ".", "punct", 2),
                ]
            ],
            entities=[(0, 2, "PERSON")],
            noun_chunks=[(0, 2), (3, 6)],
        )
    )

    appositive_match(state)

    assert not _same(state, (0, 2), (3, 6))


def test_appositive_does_not_merge_a_coordinated_list():
    """``Paris , London , and Rome are cities .`` is a list (``conj``), not an apposition."""
    state = _state(
        _build(
            [
                [
                    Tok("Paris", "PROPN", "NNP", "nsubj", 6, GPE),
                    Tok(",", "PUNCT", ",", "punct", 0),
                    Tok("London", "PROPN", "NNP", "conj", 0, GPE),
                    Tok(",", "PUNCT", ",", "punct", 2),
                    Tok("and", "CCONJ", "CC", "cc", 2),
                    Tok("Rome", "PROPN", "NNP", "conj", 2, GPE),
                    Tok("are", "AUX", "VBP", "ROOT", None, BE),
                    Tok("cities", "NOUN", "NNS", "attr", 6),
                    Tok(".", "PUNCT", ".", "punct", 6),
                ]
            ],
            entities=[(0, 1, "GPE"), (2, 3, "GPE"), (5, 6, "GPE")],
        )
    )

    appositive_match(state)

    assert not _same(state, (0, 1), (2, 3))
    assert not _same(state, (2, 3), (5, 6))
    assert not _same(state, (0, 1), (5, 6))


# --------------------------------------------------------------------------------------------------------------------
# AC2: Predicate Nominative sieve
# --------------------------------------------------------------------------------------------------------------------


def _copular_doc(*between: Tok, copula: str = "is") -> Document:
    """``Boris Johnson <between...> <copula> the prime minister .``; the predicate NP starts after the copula.

    Every ``between`` token must attach to the copula (sentence-local index ``2 + len(between)``).
    """
    cop = 2 + len(between)
    sentence = [
        BORIS_JOHNSON[0],
        dataclasses.replace(BORIS_JOHNSON[1], head=cop),
        *between,
        Tok(copula, "AUX", "VBZ" if copula == "is" else "VBD" if copula == "was" else "VB", "ROOT", None, BE),
        Tok("the", "DET", "DT", "det", cop + 3),
        Tok("prime", "ADJ", "JJ", "amod", cop + 3),
        Tok("minister", "NOUN", "NN", "attr", cop),
        Tok(".", "PUNCT", ".", "punct", cop),
    ]
    return _build([sentence], entities=[(0, 2, "PERSON")], noun_chunks=[(0, 2), (cop + 1, cop + 4)])


@pytest.mark.parametrize("copula", ["is", "was"])
def test_predicate_nominative_merges_a_copular_subject_and_complement(copula: str):
    state = _state(_copular_doc(copula=copula))

    predicate_nominative_match(state)

    assert _same(state, (0, 2), (3, 6))


def test_predicate_nominative_is_blocked_by_negation():
    """``Boris Johnson is not the prime minister .``"""
    doc = _build(
        [
            [
                BORIS_JOHNSON[0],
                dataclasses.replace(BORIS_JOHNSON[1], head=2),
                Tok("is", "AUX", "VBZ", "ROOT", None, BE),
                Tok("not", "PART", "RB", "neg", 2),
                Tok("the", "DET", "DT", "det", 6),
                Tok("prime", "ADJ", "JJ", "amod", 6),
                Tok("minister", "NOUN", "NN", "attr", 2),
                Tok(".", "PUNCT", ".", "punct", 2),
            ]
        ],
        entities=[(0, 2, "PERSON")],
        noun_chunks=[(0, 2), (4, 7)],
    )
    state = _state(doc)

    predicate_nominative_match(state)

    assert not _same(state, (0, 2), (4, 7))


@pytest.mark.parametrize("modal", ["might", "would", "could", "may", "should", "must", "can", "will", "shall"])
def test_predicate_nominative_is_blocked_by_a_modal(modal: str):
    """``Boris Johnson <modal> be the prime minister .``"""
    state = _state(_copular_doc(Tok(modal, "AUX", "MD", "aux", 3), copula="be"))
    before = _snapshot(state)

    predicate_nominative_match(state)

    assert not _same(state, (0, 2), (4, 7))
    assert _snapshot(state) == before


def test_predicate_nominative_ignores_a_non_copular_verb():
    """``Boris Johnson met the prime minister .``"""
    doc = _build(
        [
            [
                BORIS_JOHNSON[0],
                dataclasses.replace(BORIS_JOHNSON[1], head=2),
                Tok("met", "VERB", "VBD", "ROOT"),
                Tok("the", "DET", "DT", "det", 5),
                Tok("prime", "ADJ", "JJ", "amod", 5),
                Tok("minister", "NOUN", "NN", "dobj", 2),
                Tok(".", "PUNCT", ".", "punct", 2),
            ]
        ],
        entities=[(0, 2, "PERSON")],
        noun_chunks=[(0, 2), (3, 6)],
    )
    state = _state(doc)

    predicate_nominative_match(state)

    assert not _same(state, (0, 2), (3, 6))


def test_appositive_and_predicate_nominative_passes_stay_separate():
    copular = _state(_copular_doc())
    appositive_match(copular)
    assert not _same(copular, (0, 2), (3, 6))

    appositive = _state(_boris_appositive_doc())
    predicate_nominative_match(appositive)
    assert not _same(appositive, (0, 2), (3, 6))


# --------------------------------------------------------------------------------------------------------------------
# AC3: Role Appositive sieve
# --------------------------------------------------------------------------------------------------------------------


def _role_doc(modifiers: Sequence[str], name: Sequence[str], verb: str = "spoke") -> Document:
    """``<modifiers...> <name...> <verb> .``: all PROPN compounds of the last name token; ``name`` is a PERSON.

    The whole NP is a noun chunk ``(0, len(modifiers) + len(name))``.
    """
    n = len(modifiers) + len(name)
    head = n - 1
    tokens = [Tok(w, "PROPN", "NNP", "compound", head) for w in modifiers]
    tokens += [Tok(w, "PROPN", "NNP", "compound", head, PERSON) for w in name[:-1]]
    tokens.append(Tok(name[-1], "PROPN", "NNP", "nsubj", n, PERSON))
    tokens += [Tok(verb, "VERB", "VBD", "ROOT"), Tok(".", "PUNCT", ".", "punct", n)]
    return _build([tokens], entities=[(len(modifiers), n, "PERSON")], noun_chunks=[(0, n)])


def _role_state(
    modifiers: Sequence[str],
    name: Sequence[str],
    *,
    verb: str = "spoke",
    overrides: dict[tuple[int, int], dict[str, Any]] | None = None,
) -> CorefState:
    """Build a ``CorefState`` for ``_role_doc`` with an explicit outer title+name mention.

    Story 148 filters the untrimmed ``<role> <name>`` NP out of ``extract_sieve_mentions`` when a coreferent entity
    covers its head, so these sieve-level unit tests inject the outer mention directly alongside the extracted name.
    """
    n = len(modifiers) + len(name)
    doc = _role_doc(modifiers, name, verb=verb)
    _LIVE_DOCUMENTS.append(doc)
    extracted = extract_sieve_mentions(doc)
    assert all((m.start, m.end) != (0, n) for m in extracted)
    outer = SieveMention(
        index=0,
        start=0,
        end=n,
        sentence_index=0,
        text=" ".join((*modifiers, *name)),
        head=doc.text.tokens[n - 1],
        is_proper=True,
    )
    mentions = [outer, *(dataclasses.replace(m, index=i) for i, m in enumerate(extracted, start=1))]
    if overrides:
        mentions = [
            dataclasses.replace(m, **{k: frozenset(v) for k, v in overrides.get((m.start, m.end), {}).items()})
            for m in mentions
        ]
    return CorefState(mentions)


@pytest.mark.parametrize(
    ("modifiers", "name"),
    [
        (["Prime", "Minister"], ["Boris", "Johnson"]),
        (["CEO"], ["Tim", "Cook"]),
    ],
    ids=["prime-minister-boris-johnson", "ceo-tim-cook"],
)
def test_role_appositive_merges_a_title_modifier_with_its_proper_name(modifiers: list[str], name: list[str]):
    n = len(modifiers) + len(name)
    state = _role_state(modifiers, name)

    role_appositive_match(state)

    assert _same(state, (0, n), (len(modifiers), n))


@pytest.mark.parametrize(
    ("modifiers", "name"),
    [
        (["Hurricane"], ["Katrina"]),
        (["Toyota"], ["Camry"]),
    ],
    ids=["hurricane-katrina", "toyota-camry"],
)
def test_role_appositive_blocks_an_inanimate_modifier(modifiers: list[str], name: list[str]):
    n = len(modifiers) + len(name)
    state = _role_state(modifiers, name, verb="struck")

    role_appositive_match(state)

    assert not _same(state, (0, n), (len(modifiers), n))


def test_role_appositive_blocks_a_gender_incompatible_title():
    """``Actress John Smith``: the lexicon marks ``actress`` feminine and ``John`` masculine."""
    state = _role_state(["Actress"], ["John", "Smith"], verb="sang")

    role_appositive_match(state)

    assert not _same(state, (0, 3), (1, 3))


def test_role_appositive_does_not_merge_a_plain_appositive():
    state = _state(_boris_appositive_doc())

    role_appositive_match(state)

    assert not _same(state, (0, 2), (3, 6))


# --------------------------------------------------------------------------------------------------------------------
# AC4: Acronym sieve
# --------------------------------------------------------------------------------------------------------------------


def _bbb_doc() -> Document:
    """``The Better Business Bureau warned . BBB agreed .``: (1, 4) and (6, 7) are ORG entities."""
    return _build(
        [
            [
                Tok("The", "DET", "DT", "det", 3),
                Tok("Better", "PROPN", "NNP", "compound", 3, ORG),
                Tok("Business", "PROPN", "NNP", "compound", 3, ORG),
                Tok("Bureau", "PROPN", "NNP", "nsubj", 4, ORG),
                Tok("warned", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 4),
            ],
            [
                Tok("BBB", "PROPN", "NNP", "nsubj", 1, ORG),
                Tok("agreed", "VERB", "VBD", "ROOT"),
                Tok(".", "PUNCT", ".", "punct", 1),
            ],
        ],
        entities=[(1, 4, "ORG"), (6, 7, "ORG")],
        noun_chunks=[(0, 4)],
    )


def test_acronym_merges_a_dynamic_initialism_end_to_end():
    state = _state(_bbb_doc())

    acronym_match(state)

    assert _same(state, (1, 4), (6, 7))


def _pair(a: str, b: str, *, language_code: str = "en") -> CorefState:
    mentions = [_m(i, text, is_proper=any(w[:1].isupper() for w in text.split())) for i, text in enumerate((a, b))]
    return CorefState(mentions, language_code=language_code)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Better Business Bureau", "BBB"),
        ("BBB", "Better Business Bureau"),
        ("Federal Bureau of Investigation", "FBI"),
        ("United Kingdom", "UK"),
        ("United Nations", "UN"),
        ("United States", "US"),
    ],
)
def test_acronym_merges_capitalized_initialisms(a: str, b: str):
    state = _pair(a, b)

    acronym_match(state)

    assert state.find(0) == state.find(1)


@pytest.mark.parametrize(("a", "b"), [("California", "CA"), ("TX", "Texas")])
def test_acronym_merges_language_acronym_expansions(a: str, b: str):
    state = _pair(a, b)

    acronym_match(state)

    assert state.find(0) == state.find(1)


def test_acronym_expansions_come_from_the_state_language():
    state = _pair("California", "CA", language_code="xx")

    acronym_match(state)

    assert state.find(0) != state.find(1)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("United States", "us"),
        ("Los Angeles", "la"),
        ("California", "Ca"),
        ("California", "ca"),
        ("United Kingdom", "Uk"),
        ("Better Business Bureau", "bbb"),
        ("Better Business Bureau", "Bbb"),
        ("Bureau", "B"),
        ("Better Business Bureau", "B"),
        ("Better Business Bureau", "BB"),
        ("Better Business Bureau", "IBM"),
        ("better business bureau", "BBB"),
    ],
)
def test_acronym_rejects_lowercase_mixed_case_single_letter_and_mismatched_forms(a: str, b: str):
    state = _pair(a, b)

    acronym_match(state)

    assert state.find(0) != state.find(1)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("The European Union", "the EU"),
        ("European Union", "the EU"),
        ("the EU", "European Union"),
        ("European Union", "The EU"),
        ("United States", "the US"),
        ("United States", "the U.S."),
        ("the U.S.", "United States"),
        ("United Nations", "the UN"),
        ("Better Business Bureau", "the BBB"),
        ("Better Business Bureau", "a BBB"),
        ("International Business Machines", "an IBM"),
        ("California", "the CA"),
    ],
)
def test_acronym_merges_an_acronym_after_a_leading_article(a: str, b: str):
    state = _pair(a, b)

    acronym_match(state)

    assert state.find(0) == state.find(1)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("European Union", "EU"),
        ("United States", "U.S."),
        ("Better Business Bureau", "BBB"),
    ],
)
def test_acronym_still_merges_a_bare_acronym(a: str, b: str):
    state = _pair(a, b)

    acronym_match(state)

    assert state.find(0) == state.find(1)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("United States", "the us"),
        ("European Union", "the eu"),
        ("European Union", "The Eu"),
        ("European Union", "the"),
        ("European Union", "The"),
        ("Tokyo Heavy Engineering", "the"),
        ("Tokyo Heavy Engineering", "The"),
        ("Atlantic Network", "an"),
        ("Atlantic Network", "a"),
        ("European Union", "the E"),
        ("European Union", "the big EU"),
        ("European Union", "the EU summit"),
    ],
)
def test_acronym_rejects_a_lone_article_a_lowercase_word_or_extra_words_after_an_article(a: str, b: str):
    state = _pair(a, b)

    acronym_match(state)

    assert state.find(0) != state.find(1)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("United Nations", "the EU"),
        ("European Commission", "the EU"),
        ("United Kingdom", "the US"),
        ("Better Business Bureau", "the IBM"),
    ],
)
def test_acronym_does_not_link_an_article_acronym_to_a_non_matching_name(a: str, b: str):
    state = _pair(a, b)

    acronym_match(state)

    assert state.find(0) != state.find(1)


# --------------------------------------------------------------------------------------------------------------------
# AC5: Demonym sieve
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("American", "United States"),
        ("British", "United Kingdom"),
        ("French", "France"),
        ("Japanese", "Japan"),
        ("France", "French"),
        ("american", "United States"),
        ("JAPANESE", "japan"),
    ],
)
def test_demonym_links_a_demonym_to_its_country(a: str, b: str):
    state = _pair(a, b)

    demonym_match(state)

    assert state.find(0) == state.find(1)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("American", "France"),
        ("French", "Japan"),
        ("Japanese", "United Kingdom"),
        ("British", "United States"),
        ("French", "French"),
        ("France", "France"),
    ],
)
def test_demonym_does_not_link_unrelated_mentions(a: str, b: str):
    state = _pair(a, b)

    demonym_match(state)

    assert state.find(0) != state.find(1)


def test_demonyms_come_from_the_state_language():
    state = _pair("American", "United States", language_code="xx")

    demonym_match(state)

    assert state.find(0) != state.find(1)


def test_demonym_links_every_mention_of_the_place():
    state = CorefState([_m(0, "France"), _m(1, "the board"), _m(2, "French"), _m(3, "France")])

    demonym_match(state)

    assert state.find(0) == state.find(2) == state.find(3)
    assert state.find(1) != state.find(0)


@pytest.mark.parametrize(
    "texts",
    [
        ("North Korea", "Korean", "South Korea"),
        ("Korean", "North Korea", "South Korea"),
        ("North Korea", "South Korea", "Korean"),
        ("South Korea", "Korean", "North Korea"),
    ],
)
def test_demonym_does_not_bridge_two_distinct_korean_states(texts: tuple[str, str, str]):
    """An ambiguous demonym may link to at most one of two distinct places; it must never chain them together."""
    state = CorefState([_m(i, text, is_proper=True) for i, text in enumerate(texts)])

    demonym_match(state)

    north, south = texts.index("North Korea"), texts.index("South Korea")
    assert state.find(north) != state.find(south)


@pytest.mark.parametrize(
    "texts",
    [
        ("Europe", "European", "European Union"),
        ("European", "Europe", "European Union"),
        ("Europe", "European Union", "European"),
        ("European Union", "European", "Europe"),
    ],
)
def test_demonym_does_not_bridge_europe_and_the_european_union(texts: tuple[str, str, str]):
    state = CorefState([_m(i, text, is_proper=True) for i, text in enumerate(texts)])

    demonym_match(state)

    assert state.find(texts.index("Europe")) != state.find(texts.index("European Union"))


# --------------------------------------------------------------------------------------------------------------------
# AC6: every pass goes through CorefState, so cluster clashes and i-within-i block structurally valid links
# --------------------------------------------------------------------------------------------------------------------


def _assert_blocked_and_unchanged(
    state: CorefState, run: Callable[[CorefState], None], a: tuple[int, int], b: tuple[int, int]
):
    before = _snapshot(state)

    run(state)

    assert not _same(state, a, b)
    assert _snapshot(state) == before


def test_appositive_blocked_by_a_gender_clash():
    """``John Smith , the actress , resigned .``: the lexicon makes John masculine and actress feminine."""
    doc = _build(
        [_appositive(JOHN_SMITH, THE_ACTRESS)],
        entities=[(0, 2, "PERSON")],
        noun_chunks=[(0, 2), (3, 5)],
    )
    _LIVE_DOCUMENTS.append(doc)
    state = CorefState(extract_sieve_mentions(doc))

    _assert_blocked_and_unchanged(state, appositive_match, (0, 2), (3, 5))


def test_appositive_blocked_by_an_injected_number_clash():
    state = _with_attrs(_boris_appositive_doc(), {(3, 6): {"numbers": {"Plur"}}})

    _assert_blocked_and_unchanged(state, appositive_match, (0, 2), (3, 6))


def test_appositive_blocked_by_i_within_i_at_cluster_level():
    """``Her sister , Anna , smiled .`` with ``Her`` already linked to ``Anna``: ``Her`` sits inside ``Her sister``."""
    state = _state(_her_sister_anna_doc())
    assert state.merge(_mention(state, 0, 1).index, _mention(state, 3, 4).index) is True

    _assert_blocked_and_unchanged(state, appositive_match, (0, 2), (3, 4))


def test_predicate_nominative_blocked_by_a_number_and_animacy_clash():
    """``The company is the leaders .``: singular inanimate subject, plural animate complement."""
    doc = _build(
        [
            [
                Tok("The", "DET", "DT", "det", 1),
                Tok("company", "NOUN", "NN", "nsubj", 2),
                Tok("is", "AUX", "VBZ", "ROOT", None, BE),
                Tok("the", "DET", "DT", "det", 4),
                Tok("leaders", "NOUN", "NNS", "attr", 2),
                Tok(".", "PUNCT", ".", "punct", 2),
            ]
        ],
        noun_chunks=[(0, 2), (3, 5)],
    )
    state = _state(doc)

    _assert_blocked_and_unchanged(state, predicate_nominative_match, (0, 2), (3, 5))


def test_predicate_nominative_blocked_by_an_injected_gender_clash():
    state = _with_attrs(_copular_doc(), {(0, 2): {"genders": {"Masc"}}, (3, 6): {"genders": {"Fem"}}})

    _assert_blocked_and_unchanged(state, predicate_nominative_match, (0, 2), (3, 6))


def test_predicate_nominative_blocked_by_i_within_i_at_cluster_level():
    """``John is his father .`` with ``his`` already linked to ``John``: ``his`` sits inside ``his father``."""
    doc = _build(
        [
            [
                Tok("John", "PROPN", "NNP", "nsubj", 1, PERSON),
                Tok("is", "AUX", "VBZ", "ROOT", None, BE),
                Tok("his", "PRON", "PRP$", "poss", 3),
                Tok("father", "NOUN", "NN", "attr", 1),
                Tok(".", "PUNCT", ".", "punct", 1),
            ]
        ],
        entities=[(0, 1, "PERSON")],
        noun_chunks=[(2, 4)],
    )
    state = _state(doc)
    assert state.merge(_mention(state, 0, 1).index, _mention(state, 2, 3).index) is True

    _assert_blocked_and_unchanged(state, predicate_nominative_match, (0, 1), (2, 4))


def test_role_appositive_blocked_by_an_injected_gender_clash():
    state = _role_state(
        ["Prime", "Minister"],
        ["Boris", "Johnson"],
        overrides={(0, 4): {"genders": {"Fem"}}, (2, 4): {"genders": {"Masc"}}},
    )

    _assert_blocked_and_unchanged(state, role_appositive_match, (0, 4), (2, 4))


def test_role_appositive_blocked_by_an_injected_animacy_clash():
    state = _role_state(
        ["CEO"],
        ["Tim", "Cook"],
        overrides={(0, 3): {"animacies": {"inanimate"}}, (1, 3): {"animacies": {"animate"}}},
    )

    _assert_blocked_and_unchanged(state, role_appositive_match, (0, 3), (1, 3))


def test_acronym_blocked_by_an_injected_number_clash():
    state = _with_attrs(_bbb_doc(), {(1, 4): {"numbers": {"Sing"}}, (6, 7): {"numbers": {"Plur"}}})

    _assert_blocked_and_unchanged(state, acronym_match, (1, 4), (6, 7))


def test_acronym_blocked_by_i_within_i_at_cluster_level():
    """``BBB`` already shares a cluster with a mention that contains ``Better Business Bureau``."""
    outer = _m(0, "the Better Business Bureau chief", start=0, sentence_index=0)
    inner = _proper(1, "Better Business Bureau", start=1, sentence_index=0)
    bbb = _proper(2, "BBB", start=0, sentence_index=1)
    state = CorefState([outer, inner, bbb])
    assert state.merge(0, 2) is True
    before = _snapshot(state)

    acronym_match(state)

    assert state.find(1) != state.find(2)
    assert _snapshot(state) == before


def test_demonym_blocked_by_a_number_and_animacy_clash():
    """``the French`` (the people: plural, animate) is not ``France`` (singular, inanimate)."""
    french = _m(0, "French", numbers={"Plur"}, animacies={"animate"})
    france = _proper(1, "France", numbers={"Sing"}, animacies={"inanimate"})
    state = CorefState([french, france])
    before = _snapshot(state)

    demonym_match(state)

    assert state.find(0) != state.find(1)
    assert _snapshot(state) == before


def test_demonym_blocked_by_i_within_i_at_cluster_level():
    """``France`` already shares a cluster with a mention that contains ``French``."""
    outer = _m(0, "the French embassy", start=0, sentence_index=0)
    french = _m(1, "French", start=1, sentence_index=0)
    france = _proper(2, "France", start=0, sentence_index=1)
    state = CorefState([outer, french, france])
    assert state.merge(0, 2) is True
    before = _snapshot(state)

    demonym_match(state)

    assert state.find(1) != state.find(2)
    assert _snapshot(state) == before
