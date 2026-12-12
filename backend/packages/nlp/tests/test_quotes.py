"""Story 103: spaCy-free unit tests for quote-span detection and speaker attribution."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from lang3s.nlp.pipeline.coref._quotes import find_quote_spans, find_quote_speaker, quote_span_by_token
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
