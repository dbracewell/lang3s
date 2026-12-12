"""Quotation detection and speaker attribution for quoted-speech coreference.

Finds double-quoted spans over a document's tokens and attributes each span to the
subject of the speech verb (e.g. 'say', 'tell') that the quoted material depends on.
"""

from __future__ import annotations

from collections.abc import Sequence, Set
from dataclasses import dataclass

from lang3s.nlp.schema import Metadata, TextAnnotation

STRAIGHT_QUOTE = '"'
OPEN_CURLY_QUOTE = "“"
CLOSE_CURLY_QUOTE = "”"
SPEAKER_RELATION = "nsubj"
CLAUSAL_COMPLEMENT_RELATIONS = frozenset({"ccomp", "xcomp"})


@dataclass(frozen=True)
class AttributedQuote:
    """A quoted token span `[start, end)` (quote marks excluded) and the token heading its speaker."""

    start: int
    end: int
    speaker: TextAnnotation


def find_quote_spans(tokens: Sequence[TextAnnotation]) -> list[tuple[int, int]]:
    """Return `[start, end)` token spans enclosed by double quotes, excluding the quote marks.

    A quote closes only with a mark of its own style: a straight quote closes a straight quote
    and a curly closing quote closes a curly opening quote. While a quote is open, marks of the
    other style are ignored. An unclosed quote yields no span.
    """
    spans: list[tuple[int, int]] = []
    open_idx: int | None = None
    closing_mark: str | None = None
    for idx, tok in enumerate(tokens):
        mark = tok.content
        if open_idx is None:
            if mark == STRAIGHT_QUOTE:
                open_idx, closing_mark = idx, STRAIGHT_QUOTE
            elif mark == OPEN_CURLY_QUOTE:
                open_idx, closing_mark = idx, CLOSE_CURLY_QUOTE
        elif mark == closing_mark:
            spans.append((open_idx + 1, idx))
            open_idx, closing_mark = None, None
    return spans


def _verb_speaker(verb: TextAnnotation, start: int, end: int) -> TextAnnotation | None:
    """Return the active subject (`nsubj`) of `verb` that lies outside the quote `[start, end)`."""
    for child in verb.children:
        if child.dep == SPEAKER_RELATION and not start <= child.start < end:
            return child
    return None


def find_quote_speaker(
    tokens: Sequence[TextAnnotation],
    start: int,
    end: int,
    speech_verbs: Set[str],
) -> TextAnnotation | None:
    """Return the subject token of the speech verb that the quoted span `[start, end)` depends on.

    The quote is attributed when one of its non-punctuation tokens has a dependency head outside
    the quote that is a speech verb; the speaker is that verb's active subject outside the quote.
    """
    for tok in tokens[start:end]:
        head = tok.get(Metadata.HEAD, None)
        if not isinstance(head, int) or not 0 <= head < len(tokens) or start <= head < end:
            continue
        if tok.dep == "punct":
            continue
        verb = tokens[head]
        if verb.value != "VERB" or verb.lemma not in speech_verbs:
            continue
        speaker = _verb_speaker(verb, start, end)
        if speaker is not None:
            return speaker
    return None


def find_following_speaker(
    tokens: Sequence[TextAnnotation],
    start: int,
    end: int,
    speech_verbs: Set[str],
) -> TextAnnotation | None:
    """Return the speaker of a quote `[start, end)` that spaCy split from its trailing attribution.

    Handles `"Will I win?" Boris Johnson asked.`: when the sentence starting right after the
    closing quote mark is rooted in a speech verb with no clausal complement of its own, the
    quote is attributed to that verb's active subject.
    """
    first = end + 1
    if first >= len(tokens) or tokens[first].sentence_index == tokens[end].sentence_index:
        return None
    root = tokens[first]
    seen: set[int] = set()
    while (head := root.get(Metadata.HEAD, None)) != root.start:
        if not isinstance(head, int) or not 0 <= head < len(tokens) or head in seen:
            return None
        seen.add(head)
        root = tokens[head]
    if root.value != "VERB" or root.lemma not in speech_verbs:
        return None
    if any(child.dep in CLAUSAL_COMPLEMENT_RELATIONS for child in root.children):
        return None
    return _verb_speaker(root, start, end)


def find_attributed_quotes(tokens: Sequence[TextAnnotation], speech_verbs: Set[str]) -> list[AttributedQuote]:
    """Return every quoted span in `tokens` that a speech verb attributes to a speaker."""
    quotes: list[AttributedQuote] = []
    for start, end in find_quote_spans(tokens):
        speaker = find_quote_speaker(tokens, start, end, speech_verbs) or find_following_speaker(
            tokens, start, end, speech_verbs
        )
        if speaker is not None:
            quotes.append(AttributedQuote(start=start, end=end, speaker=speaker))
    return quotes
