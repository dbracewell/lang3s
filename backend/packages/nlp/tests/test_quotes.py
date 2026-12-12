"""Story 103: spaCy-free unit tests for quote-span detection and speaker attribution."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from lang3s.nlp.pipeline.coref._quotes import (
    AttributedQuote,
    find_attributed_quotes,
    find_quote_spans,
    find_quote_speaker,
    quote_span_by_token,
)
from lang3s.nlp.schema import Metadata, TextAnnotation


def _tokens(text: str) -> list[TextAnnotation]:
    return cast(list[TextAnnotation], [SimpleNamespace(content=part) for part in text.split()])


@pytest.mark.parametrize(
    ("text", "spans"),
    [
        ('" "', [(1, 1)]),
        ('" a " " b "', [(1, 2), (4, 5)]),
        ('" a', []),
        ("“ a", []),
        ("” a", []),
        ('" a “ b ” c "', [(1, 6)]),
        ('“ a " b " c', []),
    ],
)
def test_find_quote_spans(text: str, spans: list[tuple[int, int]]):
    assert find_quote_spans(_tokens(text)) == spans


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # empty input
        ("", []),
        # one quote: marks map to None, interior tokens map to the span
        ('" a b "', [None, (1, 3), (1, 3), None]),
        # tokens outside the quote map to None
        ('x " a " y', [None, None, (2, 3), None, None]),
        # two quotes each map their own interior tokens to their own span
        ('" a " " b c "', [None, (1, 2), None, None, (4, 6), (4, 6), None]),
        # an unclosed quote yields no span
        ('" a b', [None, None, None]),
    ],
)
def test_quote_span_by_token(text: str, expected: list[tuple[int, int] | None]):
    assert quote_span_by_token(_tokens(text)) == expected


class _Tok:
    def __init__(self, content: str, start: int, *, head: int | None = None, lemma: str = "", dep: str = ""):
        self.content = content
        self.start = start
        self.lemma = lemma
        self.dep = dep
        self.children: list[_Tok] = []
        self._meta: dict[Any, Any] = {} if head is None else {Metadata.HEAD: head}

    def get(self, key: Any, default: Any = None) -> Any:
        return self._meta.get(key, default)


@pytest.mark.parametrize("bad_head", [999, -1])
def test_find_quote_speaker_ignores_out_of_range_head(bad_head: int):
    # tokens: " hi " Boris said
    subject = _Tok("Boris", 3, head=4, dep="nsubj")
    verb = _Tok("said", 4, head=4, lemma="say", dep="ROOT")
    verb.children = [subject]
    tokens = [
        _Tok('"', 0, head=4),
        _Tok("hi", 1, head=bad_head),
        _Tok('"', 2, head=4),
        subject,
        verb,
    ]
    assert find_quote_speaker(cast(list[TextAnnotation], tokens), 1, 2, frozenset({"say"})) is None


# --------------------------------------------------------------------------------------------------
# Story 105 AC5: a quote running over several paragraphs, where each paragraph reopens with a quote
# mark and only the last closes it, is one span. A paragraph break is any whitespace token that
# contains a newline.
# --------------------------------------------------------------------------------------------------


def _token_list(*contents: str) -> list[TextAnnotation]:
    return cast(list[TextAnnotation], [SimpleNamespace(content=part) for part in contents])


@pytest.mark.parametrize(
    ("contents", "spans"),
    [
        # " a . ¶ " b . "  -> one span from a to b
        (('"', "a", ".", "\n\n", '"', "b", ".", '"'), [(1, 7)]),
        # a single newline counts as a paragraph break
        (('"', "a", ".", "\n", '"', "b", ".", '"'), [(1, 7)]),
        # three paragraphs, only the last one closes
        (('"', "a", ".", "\n\n", '"', "b", ".", "\n\n", '"', "c", ".", '"'), [(1, 11)]),
        # curly quotes: the continuation paragraph reopens with an opening curly mark
        (("“", "a", ".", "\n\n", "“", "b", ".", "”"), [(1, 7)]),
    ],
)
def test_ac5_find_quote_spans_multi_paragraph_quote_is_one_span(
    contents: tuple[str, ...], spans: list[tuple[int, int]]
):
    assert find_quote_spans(_token_list(*contents)) == spans


@pytest.mark.parametrize(
    ("contents", "spans"),
    [
        # the previous paragraph's quote was closed: the next opening mark starts a new quote
        (('"', "a", ".", '"', "\n\n", '"', "b", ".", '"'), [(1, 3), (6, 8)]),
        # a whitespace token with no newline is not a paragraph break: the second mark closes
        (('"', "a", "  ", '"', "b", '"'), [(1, 3)]),
        # no paragraph break between the quote marks: unchanged pairing
        (('"', "a", '"', "b", '"'), [(1, 2)]),
    ],
)
def test_ac5_guard_find_quote_spans_paragraph_break_rules(contents: tuple[str, ...], spans: list[tuple[int, int]]):
    assert find_quote_spans(_token_list(*contents)) == spans


def test_ac5_quote_span_by_token_covers_every_paragraph_of_a_multi_paragraph_quote():
    tokens = _token_list('"', "a", ".", "\n\n", '"', "b", ".", '"', "x")
    assert quote_span_by_token(tokens) == [None] + [(1, 7)] * 6 + [None, None]


# --------------------------------------------------------------------------------------------------
# Story 107: `find_attributed_quotes` records the addressee of a quote: the direct object (`dobj`) of
# the speech verb that attributes it, when that object is in narration (outside every quote), in the
# quote's paragraph, and names a person (a proper noun, a PERSON entity, a person title, or a personal
# pronoun). Tokens are spaCy-free stand-ins whose `children` are derived from the other tokens' HEAD.
# --------------------------------------------------------------------------------------------------

ADDRESSEE_SPEECH_VERBS = frozenset({"say", "tell", "ask"})


class _ParsedTok:
    def __init__(
        self,
        content: str,
        start: int,
        value: str,
        dep: str,
        head: int,
        *,
        lemma: str | None = None,
        ent: str | None = None,
        sentence_index: int = 0,
    ):
        self.content = content
        self.start = start
        self.value = value
        self.dep = dep
        self.lemma = (lemma or content).lower()
        self.sentence_index = sentence_index
        self.children: list[_ParsedTok] = []
        self._meta: dict[Any, Any] = {Metadata.HEAD: head}
        if ent is not None:
            self._meta[Metadata.ENT_TYPE] = ent

    def get(self, key: Any, default: Any = None) -> Any:
        return self._meta.get(key, default)


def _parsed(tokens: list[_ParsedTok]) -> list[TextAnnotation]:
    for tok in tokens:
        tok.children = [other for other in tokens if other is not tok and other.get(Metadata.HEAD) == tok.start]
    return cast(list[TextAnnotation], tokens)


def _told(obj: str, value: str, ent: str | None = None, verb: str = "told", lemma: str = "tell") -> list[_ParsedTok]:
    """`" You win , " Boris <verb> <obj> .` with `<obj>` the direct object of the speech verb."""
    return [
        _ParsedTok('"', 0, "PUNCT", "punct", 6),
        _ParsedTok("You", 1, "PRON", "nsubj", 2),
        _ParsedTok("win", 2, "VERB", "ccomp", 6),
        _ParsedTok(",", 3, "PUNCT", "punct", 6),
        _ParsedTok('"', 4, "PUNCT", "punct", 6),
        _ParsedTok("Boris", 5, "PROPN", "nsubj", 6, ent="PERSON"),
        _ParsedTok(verb, 6, "VERB", "ROOT", 6, lemma=lemma),
        _ParsedTok(obj, 7, value, "dobj", 6, ent=ent),
        _ParsedTok(".", 8, "PUNCT", "punct", 6),
    ]


def _single_quote(tokens: list[TextAnnotation], person_titles: frozenset[str] = frozenset()) -> AttributedQuote:
    quotes = find_attributed_quotes(tokens, ADDRESSEE_SPEECH_VERBS, frozenset(), person_titles)
    assert len(quotes) == 1, f"expected one attributed quote, found {len(quotes)}"
    return quotes[0]


# Design: AttributedQuote.addressee defaults to None so existing constructions keep working.
def test_ac3_attributed_quote_addressee_defaults_to_none():
    speaker = cast(TextAnnotation, _ParsedTok("Boris", 0, "PROPN", "nsubj", 1))
    quote = AttributedQuote(start=0, end=1, speaker=speaker)
    assert quote.addressee is None


# AC1: a person direct object of the speech verb is the quote's addressee.
@pytest.mark.parametrize(
    ("obj", "value", "ent", "person_titles"),
    [
        # proper noun naming a person
        ("Keir", "PROPN", "PERSON", frozenset()),
        # PERSON entity not tagged PROPN
        ("starmer", "NOUN", "PERSON", frozenset()),
        # proper noun spaCy tags ORG (all-caps surnames)
        ("STARMER", "PROPN", "ORG", frozenset()),
        # person title
        ("minister", "NOUN", None, frozenset({"minister"})),
        # personal pronouns
        ("him", "PRON", None, frozenset()),
        ("her", "PRON", None, frozenset()),
        ("me", "PRON", None, frozenset()),
        ("them", "PRON", None, frozenset()),
        ("us", "PRON", None, frozenset()),
    ],
)
def test_ac1_person_direct_object_is_addressee(obj: str, value: str, ent: str | None, person_titles: frozenset[str]):
    quote = _single_quote(_parsed(_told(obj, value, ent)), person_titles)
    assert quote.speaker.content == "Boris"
    assert quote.addressee is not None
    assert quote.addressee.content == obj
    assert quote.addressee.start == 7


# AC3: a speech verb with no direct object gives no addressee.
def test_ac3_no_direct_object_gives_no_addressee():
    tokens = _parsed(
        [
            _ParsedTok('"', 0, "PUNCT", "punct", 6),
            _ParsedTok("You", 1, "PRON", "nsubj", 2),
            _ParsedTok("win", 2, "VERB", "ccomp", 6),
            _ParsedTok(",", 3, "PUNCT", "punct", 6),
            _ParsedTok('"', 4, "PUNCT", "punct", 6),
            _ParsedTok("Boris", 5, "PROPN", "nsubj", 6, ent="PERSON"),
            _ParsedTok("said", 6, "VERB", "ROOT", 6, lemma="say"),
            _ParsedTok(".", 7, "PUNCT", "punct", 6),
        ]
    )
    quote = _single_quote(tokens)
    assert quote.speaker.content == "Boris"
    assert quote.addressee is None


# AC3: a direct object that does not name a person gives no addressee.
@pytest.mark.parametrize(
    ("obj", "value", "ent", "verb", "lemma"),
    [
        # `asked the question`
        ("question", "NOUN", None, "asked", "ask"),
        # a place named by a proper noun
        ("London", "PROPN", "GPE", "told", "tell"),
        # a date
        ("Monday", "PROPN", "DATE", "told", "tell"),
        # a non-personal pronoun
        ("it", "PRON", None, "told", "tell"),
    ],
)
def test_ac3_non_person_direct_object_gives_no_addressee(obj: str, value: str, ent: str | None, verb: str, lemma: str):
    quote = _single_quote(_parsed(_told(obj, value, ent, verb=verb, lemma=lemma)), frozenset({"minister"}))
    assert quote.speaker.content == "Boris"
    assert quote.addressee is None


# AC3: when the quote itself is the speech verb's object (`Boris said " Keir wins "`), the object inside
# the quote is never its addressee.
def test_ac3_direct_object_inside_a_quote_gives_no_addressee():
    tokens = _parsed(
        [
            _ParsedTok("Boris", 0, "PROPN", "nsubj", 1, ent="PERSON"),
            _ParsedTok("said", 1, "VERB", "ROOT", 1, lemma="say"),
            _ParsedTok('"', 2, "PUNCT", "punct", 1),
            _ParsedTok("Keir", 3, "PROPN", "dobj", 1, ent="PERSON"),
            _ParsedTok('"', 4, "PUNCT", "punct", 1),
        ]
    )
    quote = _single_quote(tokens)
    assert (quote.start, quote.end) == (3, 4)
    assert quote.speaker.content == "Boris"
    assert quote.addressee is None


# AC3: a direct object across a paragraph break from the quote is not its addressee.
def test_ac3_direct_object_in_another_paragraph_gives_no_addressee():
    tokens = _parsed(
        [
            _ParsedTok('"', 0, "PUNCT", "punct", 6),
            _ParsedTok("You", 1, "PRON", "nsubj", 2),
            _ParsedTok("win", 2, "VERB", "ccomp", 6),
            _ParsedTok(",", 3, "PUNCT", "punct", 6),
            _ParsedTok('"', 4, "PUNCT", "punct", 6),
            _ParsedTok("Boris", 5, "PROPN", "nsubj", 6, ent="PERSON"),
            _ParsedTok("told", 6, "VERB", "ROOT", 6, lemma="tell"),
            _ParsedTok("\n\n", 7, "SPACE", "dep", 6),
            _ParsedTok("Keir", 8, "PROPN", "dobj", 6, ent="PERSON"),
            _ParsedTok(".", 9, "PUNCT", "punct", 6),
        ]
    )
    quote = _single_quote(tokens)
    assert quote.speaker.content == "Boris"
    assert quote.addressee is None


# AC3: a colon label (`Boris : " You win "`) names a speaker but no addressee.
def test_ac3_colon_label_gives_no_addressee():
    tokens = _parsed(
        [
            _ParsedTok("Boris", 0, "PROPN", "ROOT", 0, ent="PERSON"),
            _ParsedTok(":", 1, "PUNCT", "punct", 0),
            _ParsedTok('"', 2, "PUNCT", "punct", 0),
            _ParsedTok("You", 3, "PRON", "nsubj", 4),
            _ParsedTok("win", 4, "VERB", "appos", 0),
            _ParsedTok('"', 5, "PUNCT", "punct", 0),
        ]
    )
    quote = _single_quote(tokens)
    assert quote.speaker.content == "Boris"
    assert quote.addressee is None


# AC3: a place name spelled like a pronoun (`told the US`) is not a person addressee; only a PRON
# `us` is.
@pytest.mark.parametrize(
    ("obj", "value", "ent", "is_addressee"),
    [
        ("US", "PROPN", "GPE", False),
        ("us", "PRON", None, True),
    ],
)
def test_ac3_place_named_us_is_not_a_personal_pronoun_addressee(
    obj: str, value: str, ent: str | None, is_addressee: bool
):
    quote = _single_quote(_parsed(_told(obj, value, ent)))
    assert quote.speaker.content == "Boris"
    assert (quote.addressee is not None) is is_addressee
