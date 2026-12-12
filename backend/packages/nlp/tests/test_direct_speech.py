"""Story 106: spaCy-free unit tests for unquoted direct-speech detection (`find_unquoted_speech`).

Tokens are minimal stand-ins carrying the attributes a parsed token exposes. Each token's `children`
are derived from the other tokens' `HEAD`, as `TextAnnotation.children` does, so malformed parses
(cycles, out-of-range heads, negative starts) can be built directly.
"""

from __future__ import annotations

import threading
from typing import Any, cast

import pytest

from lang3s.nlp.pipeline.coref._direct_speech import find_unquoted_speech
from lang3s.nlp.pipeline.coref._quotes import AttributedQuote
from lang3s.nlp.schema import Metadata, TextAnnotation

SPEECH_VERBS = frozenset({"say", "tell"})


class _Tok:
    def __init__(self, content: str, start: int, value: str, dep: str, head: int, lemma: str | None = None):
        self.content = content
        self.start = start
        self.value = value
        self.dep = dep
        self.lemma = (lemma or content).lower()
        self.children: list[_Tok] = []
        self._meta: dict[Any, Any] = {Metadata.HEAD: head}

    def get(self, key: Any, default: Any = None) -> Any:
        return self._meta.get(key, default)


def _link_children(tokens: list[_Tok]) -> list[TextAnnotation]:
    for tok in tokens:
        tok.children = [other for other in tokens if other is not tok and other.get(Metadata.HEAD) == tok.start]
    return cast(list[TextAnnotation], tokens)


def _spans(speech: list[AttributedQuote]) -> list[tuple[int, int, str]]:
    return sorted((span.start, span.end, span.speaker.content) for span in speech)


def _run(tokens: list[TextAnnotation], timeout: float = 5.0) -> list[AttributedQuote]:
    """Call `find_unquoted_speech`, failing (not hanging) if it does not return within `timeout` seconds."""
    result: list[list[AttributedQuote]] = []
    errors: list[BaseException] = []

    def target() -> None:
        try:
            result.append(find_unquoted_speech(tokens, SPEECH_VERBS))
        except BaseException as exc:  # re-raised in the test thread
            errors.append(exc)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout)
    assert not thread.is_alive(), "find_unquoted_speech did not return (possible infinite loop)"
    if errors:
        raise errors[0]
    return result[0]


def _fronted(clause_head: int = 4, verb_head: int = 4, pronoun_start: int = 0) -> list[_Tok]:
    """`I win , Boris said .` with the clause `win` as the ccomp of `said`."""
    return [
        _Tok("I", pronoun_start, "PRON", "nsubj", 1),
        _Tok("win", 1, "VERB", "ccomp", clause_head),
        _Tok(",", 2, "PUNCT", "punct", 4),
        _Tok("Boris", 3, "PROPN", "nsubj", 4),
        _Tok("said", 4, "VERB", "ROOT", verb_head, lemma="say"),
        _Tok(".", 5, "PUNCT", "punct", 4),
    ]


# Positive control (AC1): the well-formed stand-in parse yields one fronted span, so the malformed
# cases below cannot pass vacuously.
def test_ac1_well_formed_fronted_speech_yields_span():
    assert _spans(_run(_link_children(_fronted()))) == [(0, 2, "Boris")]


# AC1 robustness: a dependency cycle (the speech verb headed by its own reported clause) does not hang
# and yields no span.
def test_dependency_cycle_does_not_hang_and_yields_no_span():
    tokens = _link_children(_fronted(verb_head=1))
    assert _run(tokens) == []


@pytest.mark.parametrize("bad_head", [999, -1])
def test_out_of_range_clause_head_does_not_raise(bad_head: int):
    tokens = _link_children(_fronted(clause_head=bad_head))
    assert _run(tokens) == []


@pytest.mark.parametrize("bad_head", [999, -1])
def test_out_of_range_head_on_other_token_does_not_raise(bad_head: int):
    tokens = _fronted()
    tokens[5]._meta[Metadata.HEAD] = bad_head
    speech = _run(_link_children(tokens))
    assert all(0 <= span.start < span.end <= len(tokens) for span in speech)


def test_negative_token_start_does_not_raise():
    tokens = _link_children(_fronted(pronoun_start=-1))
    speech = _run(tokens)
    assert all(0 <= span.start < span.end <= len(tokens) for span in speech)


# AC1: nested fronted reported clauses (`I win , Boris said , Keir told .`) never produce overlapping
# spans, so each "I" has a single speech context and a single speaker.
def test_nested_fronted_clauses_do_not_produce_overlapping_spans():
    tokens = _link_children(
        [
            _Tok("I", 0, "PRON", "nsubj", 1),
            _Tok("win", 1, "VERB", "ccomp", 4),
            _Tok(",", 2, "PUNCT", "punct", 4),
            _Tok("Boris", 3, "PROPN", "nsubj", 4),
            _Tok("said", 4, "VERB", "ccomp", 7, lemma="say"),
            _Tok(",", 5, "PUNCT", "punct", 7),
            _Tok("Keir", 6, "PROPN", "nsubj", 7),
            _Tok("told", 7, "VERB", "ROOT", 7, lemma="tell"),
            _Tok(".", 8, "PUNCT", "punct", 7),
        ]
    )
    spans = _spans(_run(tokens))
    assert spans, "expected at least one fronted span"
    for (start_a, end_a, _), (start_b, end_b, _) in zip(spans, spans[1:]):
        assert end_a <= start_b, f"overlapping spans {spans}"
