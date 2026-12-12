"""Unquoted direct-speech detection for quoted-speech coreference.

Finds direct speech written without quote marks and attributes it to a speaker, as an
`AttributedQuote` like a quoted span: a reported clause fronted before its speech verb
(`I'm not resigning, Boris Johnson told the BBC.`), and the rest of a line after a transcript
speaker label (`JOHNSON: I think we should leave.`). A reported clause after its speech verb is
indirect speech and is never attributed.
"""

from __future__ import annotations

from collections.abc import Sequence, Set

from lang3s.nlp.schema import Metadata, TextAnnotation

from ._quotes import (
    CLOSE_CURLY_QUOTE,
    OPEN_CURLY_QUOTE,
    SPEAKER_RELATION,
    STRAIGHT_QUOTE,
    AttributedQuote,
    QuoteMap,
    find_attributed_quotes,
    is_paragraph_break,
    is_person_label_head,
    paragraph_ids,
    quote_span_by_token,
)

QUOTE_MARKS = frozenset({STRAIGHT_QUOTE, OPEN_CURLY_QUOTE, CLOSE_CURLY_QUOTE})
REPORTED_CLAUSE_RELATION = "ccomp"
ADVERBIAL_CLAUSE_RELATION = "advcl"
SUBORDINATOR_RELATIONS = frozenset({"mark"})
AUXILIARY_RELATIONS = frozenset({"aux", "auxpass"})
# Penn tags of an adverbial clause verb that can head direct speech: base form (imperative) or finite
DIRECT_CLAUSE_VERB_TAGS = frozenset({"VB", "VBD", "VBP", "VBZ"})
FINITE_AUX_TAGS = frozenset({"MD", "VBD", "VBP", "VBZ"})
INFINITIVE_TO_TAG = "TO"
# Part-of-speech tags allowed before the name in a transcript label (e.g. "The prime minister:")
LABEL_MODIFIER_TAGS = frozenset({"DET", "ADJ"})

SpeechMap = list[tuple[int, int] | None]


def _is_quoted(tokens: Sequence[TextAnnotation], start: int, end: int, quote_of_token: QuoteMap) -> bool:
    """Whether any token in `[start, end)` is a quote mark or lies inside a closed quote."""
    return any(tokens[idx].content in QUOTE_MARKS or quote_of_token[idx] is not None for idx in range(start, end))


class _Dependencies:
    """Dependency children of each token index, indexed once, with memoized subtree bounds.

    `TextAnnotation.children` rescans the sentence on every access, so walking subtrees through it
    is quadratic in sentence length; this index keeps every walk over a document linear.
    """

    def __init__(self, tokens: Sequence[TextAnnotation]) -> None:
        self.children: list[list[int]] = [[] for _ in tokens]
        for idx, tok in enumerate(tokens):
            head = tok.get(Metadata.HEAD, None)
            if isinstance(head, int) and 0 <= head < len(tokens) and head != idx:
                self.children[head].append(idx)
        self._bounds: dict[int, tuple[int, int] | None] = {}

    def subtree_bounds(self, root: int) -> tuple[int, int] | None:
        """Return the first and last token index in `root`'s subtree, or None if it holds a dependency cycle."""
        if root in self._bounds:
            return self._bounds[root]
        order: list[int] = []
        stack = [root]
        seen = {root}
        while stack:
            node = stack.pop()
            order.append(node)
            for child in self.children[node]:
                if child in seen or (child in self._bounds and self._bounds[child] is None):
                    # Each token has one head, so reaching a token twice means a cycle
                    self._bounds.update(dict.fromkeys(order))
                    return None
                seen.add(child)
                if child not in self._bounds:
                    stack.append(child)
        for node in reversed(order):
            low = high = node
            for child in self.children[node]:
                bounds = self._bounds[child]
                if bounds is not None:
                    low, high = min(low, bounds[0]), max(high, bounds[1])
            self._bounds[node] = (low, high)
        return self._bounds[root]

    def has_child(self, tokens: Sequence[TextAnnotation], idx: int, deps: Set[str]) -> bool:
        """Whether token `idx` has a dependent whose relation is in `deps`."""
        return any(tokens[child].dep in deps for child in self.children[idx])


def _is_speech_clause(tokens: Sequence[TextAnnotation], deps: _Dependencies, idx: int, head: int) -> bool:
    """Whether token `idx`, a dependent of verb `head`, can head a fronted reported clause.

    A `ccomp` qualifies; so does an imperative or finite `advcl` (`Give me a break, he said.`), but
    never a participle (`Seeing me, he said ...`) or an infinitive. Neither may open with a
    subordinator (`That I was wrong, he admitted.`), which makes it indirect speech.
    """
    clause = tokens[idx]
    if deps.has_child(tokens, idx, SUBORDINATOR_RELATIONS):
        return False
    if clause.dep == REPORTED_CLAUSE_RELATION:
        return True
    if clause.dep != ADVERBIAL_CLAUSE_RELATION or any(
        tokens[child].get(Metadata.TAG, None) == INFINITIVE_TO_TAG for child in deps.children[idx]
    ):
        return False
    return clause.get(Metadata.TAG, None) in DIRECT_CLAUSE_VERB_TAGS or any(
        tokens[child].dep in AUXILIARY_RELATIONS and tokens[child].get(Metadata.TAG, None) in FINITE_AUX_TAGS
        for child in deps.children[idx]
    )


def _fronted_speech(
    tokens: Sequence[TextAnnotation],
    deps: _Dependencies,
    idx: int,
    speech_verbs: Set[str],
    quote_of_token: QuoteMap,
    paragraphs: Sequence[int],
) -> AttributedQuote | None:
    """Return the direct speech token `idx` heads when it is fronted before its speech verb, or None.

    The clause must be the verb's reported clause, lie wholly before the verb, end at a comma, and
    hold no quote marks; the verb must be in narration with its subject after the comma, outside
    every quote, and the clause, verb and subject must share a paragraph.
    """
    head = tokens[idx].get(Metadata.HEAD, None)
    if not isinstance(head, int) or not idx < head < len(tokens):
        return None
    verb = tokens[head]
    if verb.value != "VERB" or verb.lemma not in speech_verbs or quote_of_token[head] is not None:
        return None
    if not _is_speech_clause(tokens, deps, idx, head):
        return None
    bounds = deps.subtree_bounds(idx)
    if bounds is None:
        return None
    start, comma = bounds[0], bounds[1] + 1
    if comma >= head or tokens[comma].content != "," or _is_quoted(tokens, start, comma, quote_of_token):
        return None
    if paragraphs[start] != paragraphs[head]:
        return None
    for child in deps.children[head]:
        speaker = tokens[child]
        if (
            speaker.dep == SPEAKER_RELATION
            and child > comma
            and paragraphs[child] == paragraphs[head]
            and not _is_quoted(tokens, child, child + 1, quote_of_token)
        ):
            return AttributedQuote(start=start, end=comma, speaker=speaker)
    return None


def _line_ranges(tokens: Sequence[TextAnnotation]) -> list[tuple[int, int]]:
    """Split `tokens` into `[start, end)` lines, excluding the newline tokens that separate them."""
    lines: list[tuple[int, int]] = []
    start = 0
    for idx, tok in enumerate(tokens):
        if is_paragraph_break(tok):
            lines.append((start, idx))
            start = idx + 1
    lines.append((start, len(tokens)))
    return lines


def _labelled_speech(
    tokens: Sequence[TextAnnotation],
    start: int,
    end: int,
    person_titles: Set[str],
    quote_of_token: QuoteMap,
) -> AttributedQuote | None:
    """Return the rest of the line `[start, end)` after a transcript speaker label, or None.

    The line must open with a name, optionally after determiners and adjectives, followed by a
    colon (`JOHNSON:`, `The prime minister:`). The name is a proper noun, a PERSON entity or one
    of `person_titles`, so `Note:` names no speaker. A line whose speech opens with a quote mark,
    or whose label is quoted, is left to quote attribution.
    """
    while start < end and tokens[start].content.isspace():
        start += 1
    colon = start
    while colon < end and (
        tokens[colon].value in LABEL_MODIFIER_TAGS or is_person_label_head(tokens[colon], person_titles)
    ):
        colon += 1
    if colon == start or colon + 1 >= end or tokens[colon].content != ":":
        return None
    speaker = tokens[colon - 1]
    if not is_person_label_head(speaker, person_titles) or _is_quoted(tokens, start, colon + 1, quote_of_token):
        return None
    first = colon + 1
    while first < end and tokens[first].content.isspace():
        first += 1
    if first == end or tokens[first].content in QUOTE_MARKS:
        return None
    return AttributedQuote(start=colon + 1, end=end, speaker=speaker)


def find_unquoted_speech(
    tokens: Sequence[TextAnnotation],
    speech_verbs: Set[str],
    person_titles: Set[str] = frozenset(),
    quote_of_token: QuoteMap | None = None,
) -> list[AttributedQuote]:
    """Return direct speech written without quote marks, each span attributed to its speaker.

    Covers reported clauses fronted before their speech verb and lines after a transcript
    speaker label. `person_titles` (lowercase) are titles a label may name a speaker by.
    `quote_of_token` (`quote_span_by_token(tokens)`) is computed if omitted.
    """
    if quote_of_token is None:
        quote_of_token = quote_span_by_token(tokens)
    speech: list[AttributedQuote] = []
    for start, end in _line_ranges(tokens):
        labelled = _labelled_speech(tokens, start, end, person_titles, quote_of_token)
        if labelled is not None:
            speech.append(labelled)
    taken = [False] * len(tokens)
    for span in speech:
        taken[span.start : span.end] = [True] * (span.end - span.start)
    deps = _Dependencies(tokens)
    paragraphs = paragraph_ids(tokens)
    for idx in range(len(tokens)):
        if taken[idx] or quote_of_token[idx] is not None:
            continue
        fronted = _fronted_speech(tokens, deps, idx, speech_verbs, quote_of_token, paragraphs)
        if fronted is not None and not any(taken[fronted.start : fronted.end]):
            speech.append(fronted)
            taken[fronted.start : fronted.end] = [True] * (fronted.end - fronted.start)
    return speech


def find_speech_contexts(
    tokens: Sequence[TextAnnotation],
    speech_verbs: Set[str],
    attribution_phrases: Set[str] = frozenset(),
    person_titles: Set[str] = frozenset(),
) -> tuple[list[AttributedQuote], SpeechMap]:
    """Return every attributed speech span, quoted or not, and each token's speech context.

    The context of a token is the closed quote or unquoted direct-speech span `[start, end)`
    containing it, or None in narration, so one speaker's "I" can be kept apart from another's.
    """
    contexts: SpeechMap = list(quote_span_by_token(tokens))
    unquoted = find_unquoted_speech(tokens, speech_verbs, person_titles, contexts)
    for span in unquoted:
        for idx in range(span.start, span.end):
            # A quote inside labelled speech keeps its own context
            if contexts[idx] is None:
                contexts[idx] = (span.start, span.end)
    return find_attributed_quotes(tokens, speech_verbs, attribution_phrases, person_titles) + unquoted, contexts
