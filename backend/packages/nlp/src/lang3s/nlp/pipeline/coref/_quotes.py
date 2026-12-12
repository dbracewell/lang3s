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


def quote_span_by_token(tokens: Sequence[TextAnnotation]) -> list[tuple[int, int] | None]:
    """Map each token index to the closed quote span `[start, end)` containing it, or None outside quotes."""
    return _map_quote_spans(len(tokens), find_quote_spans(tokens))


def _map_quote_spans(n_tokens: int, quote_spans: Sequence[tuple[int, int]]) -> list[tuple[int, int] | None]:
    """Map each of `n_tokens` token indices to the span in `quote_spans` containing it, or None."""
    spans: list[tuple[int, int] | None] = [None] * n_tokens
    for start, end in quote_spans:
        for idx in range(start, end):
            spans[idx] = (start, end)
    return spans


QuoteMap = Sequence[tuple[int, int] | None]


def _in_any_quote(idx: int, quote_of_token: QuoteMap) -> bool:
    """Whether token `idx` lies inside a closed quote (quote marks themselves are outside)."""
    return 0 <= idx < len(quote_of_token) and quote_of_token[idx] is not None


def _verb_speaker(verb: TextAnnotation, start: int, end: int, quote_of_token: QuoteMap) -> TextAnnotation | None:
    """Return the active subject (`nsubj`) of `verb` that lies in narration, outside every quote."""
    for child in verb.children:
        if (
            child.dep == SPEAKER_RELATION
            and not start <= child.start < end
            and not _in_any_quote(child.start, quote_of_token)
        ):
            return child
    return None


def find_quote_speaker(
    tokens: Sequence[TextAnnotation],
    start: int,
    end: int,
    speech_verbs: Set[str],
    quote_of_token: QuoteMap | None = None,
) -> TextAnnotation | None:
    """Return the subject token of the speech verb that the quoted span `[start, end)` depends on.

    The quote is attributed when one of its non-punctuation tokens has a dependency head outside
    the quote that is a speech verb; the speaker is that verb's active subject outside the quote.
    Both the verb and its speaker must be in narration: a verb or subject inside any other quote
    never attributes this one. `quote_of_token` is `quote_span_by_token(tokens)`, computed if omitted.
    """
    if quote_of_token is None:
        quote_of_token = quote_span_by_token(tokens)
    for tok in tokens[start:end]:
        head = tok.get(Metadata.HEAD, None)
        if not isinstance(head, int) or not 0 <= head < len(tokens) or start <= head < end:
            continue
        if tok.dep == "punct":
            continue
        verb = tokens[head]
        if verb.value != "VERB" or verb.lemma not in speech_verbs or _in_any_quote(head, quote_of_token):
            continue
        speaker = _verb_speaker(verb, start, end, quote_of_token)
        if speaker is not None:
            return speaker
    return None


def find_following_speaker(
    tokens: Sequence[TextAnnotation],
    start: int,
    end: int,
    speech_verbs: Set[str],
    quote_of_token: QuoteMap | None = None,
) -> TextAnnotation | None:
    """Return the speaker of a quote `[start, end)` that spaCy split from its trailing attribution.

    Handles `"Will I win?" Boris Johnson asked.`: when the sentence starting right after the
    closing quote mark is rooted in a speech verb with no clausal complement of its own, the
    quote is attributed to that verb's active subject. The root verb and its speaker must be in
    narration, never inside another quote. `quote_of_token` is computed if omitted.
    """
    if quote_of_token is None:
        quote_of_token = quote_span_by_token(tokens)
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
    if root.value != "VERB" or root.lemma not in speech_verbs or _in_any_quote(root.start, quote_of_token):
        return None
    if any(child.dep in CLAUSAL_COMPLEMENT_RELATIONS for child in root.children):
        return None
    return _verb_speaker(root, start, end, quote_of_token)


def find_attributed_quotes(tokens: Sequence[TextAnnotation], speech_verbs: Set[str]) -> list[AttributedQuote]:
    """Return every quoted span in `tokens` that a speech verb attributes to a speaker."""
    spans = find_quote_spans(tokens)
    quote_of_token = _map_quote_spans(len(tokens), spans)
    quotes: list[AttributedQuote] = []
    for start, end in spans:
        speaker = find_quote_speaker(tokens, start, end, speech_verbs, quote_of_token) or find_following_speaker(
            tokens, start, end, speech_verbs, quote_of_token
        )
        if speaker is not None:
            quotes.append(AttributedQuote(start=start, end=end, speaker=speaker))
    return quotes
