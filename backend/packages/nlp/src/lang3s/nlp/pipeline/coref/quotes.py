"""Quotation detection and speaker attribution for quoted-speech coreference.

Finds double-quoted spans over a document's tokens and attributes each span to a speaker: the
subject of the speech verb (e.g. 'say', 'tell') that the quoted material depends on, the object of
an attribution phrase ('according to'), or a name or person-title label before a colon. A quote
attributed by a speech verb also records its addressee: the verb's direct object when it names a
person. A quote split by its attribution shares one speaker and addressee, and an unattributed quote
straight after an attributed one in the same paragraph takes that quote's speaker and addressee.
Speaker search never crosses a paragraph break.
"""

from __future__ import annotations

from collections.abc import Sequence, Set
from dataclasses import dataclass

from lang3s.nlp.schema import Metadata, TextAnnotation

STRAIGHT_QUOTE = '"'
OPEN_CURLY_QUOTE = "“"
CLOSE_CURLY_QUOTE = "”"
SPEAKER_RELATION = "nsubj"
ADDRESSEE_RELATION = "dobj"
# Object pronouns that name a person, so `told him` addresses someone but `told it` does not
PERSONAL_OBJECT_PRONOUNS = frozenset({"him", "her", "me", "them", "us"})
COORDINATION_RELATION = "conj"
PREPOSITIONAL_OBJECT_RELATION = "pobj"
CLAUSAL_COMPLEMENT_RELATIONS = frozenset({"ccomp", "xcomp"})
SENTENCE_FINAL_PUNCTUATION = frozenset({".", "?", "!"})
# Part-of-speech tags allowed in a speaker label before a colon (e.g. "The prime minister:")
SPEAKER_LABEL_TAGS = frozenset({"PROPN", "NOUN", "DET", "ADJ"})
SPEAKER_LABEL_HEAD_TAGS = frozenset({"PROPN", "NOUN"})
# spaCy entity types that never corefer with a pronoun
NON_COREF_ENT_TYPES = frozenset({"CARDINAL", "DATE", "TIME", "MONEY", "PERCENT", "QUANTITY", "ORDINAL"})
# Entity types that never name a person, so a label such as `London:` or `Monday:` names no speaker.
# ORG is allowed: spaCy tags some all-caps surnames ORG.
NON_PERSON_ENT_TYPES = NON_COREF_ENT_TYPES | {"GPE", "LOC", "FAC"}


@dataclass(frozen=True)
class AttributedQuote:
    """A quoted token span `[start, end)` (quote marks excluded), the token heading its speaker, and
    the token heading the person it is addressed to when the narration names one."""

    start: int
    end: int
    speaker: TextAnnotation
    addressee: TextAnnotation | None = None


def is_paragraph_break(token: TextAnnotation) -> bool:
    """Whether `token` is a whitespace token containing a newline."""
    return "\n" in token.content and token.content.isspace()


def _follows_paragraph_break(tokens: Sequence[TextAnnotation], idx: int) -> bool:
    """Whether the whitespace tokens directly before `tokens[idx]` include a paragraph break."""
    prev = idx - 1
    while prev >= 0 and tokens[prev].content.isspace():
        if is_paragraph_break(tokens[prev]):
            return True
        prev -= 1
    return False


def paragraph_ids(tokens: Sequence[TextAnnotation]) -> list[int]:
    """Map each token index to its paragraph number: the count of paragraph breaks before it."""
    ids: list[int] = []
    paragraph = 0
    for tok in tokens:
        ids.append(paragraph)
        if is_paragraph_break(tok):
            paragraph += 1
    return ids


def _crosses_paragraph(paragraphs: Sequence[int], idx: int, start: int, end: int) -> bool:
    """Whether a paragraph break lies between narration token `idx` and the quote `[start, end)`.

    A token before the quote is compared with the quote's opening paragraph and a token after
    it with the quote's closing paragraph, so a quote spanning paragraphs keeps its attribution.
    """
    if idx < start:
        return paragraphs[idx] != paragraphs[start]
    if idx >= end:
        return paragraphs[idx] != paragraphs[end]
    return False


def find_quote_spans(tokens: Sequence[TextAnnotation]) -> list[tuple[int, int]]:
    """Return `[start, end)` token spans enclosed by double quotes, excluding the quote marks.

    A quote closes only with a mark of its own style: a straight quote closes a straight quote
    and a curly closing quote closes a curly opening quote. While a quote is open, marks of the
    other style are ignored, and an opening mark right after a paragraph break continues the
    quote into the next paragraph instead of closing it. An unclosed quote yields no span.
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
        elif mark == closing_mark and not (mark == STRAIGHT_QUOTE and _follows_paragraph_break(tokens, idx)):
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


def _verb_speaker(
    tokens: Sequence[TextAnnotation],
    verb: TextAnnotation,
    start: int,
    end: int,
    quote_of_token: QuoteMap,
    paragraphs: Sequence[int],
) -> TextAnnotation | None:
    """Return the active subject (`nsubj`) of `verb` in narration, outside every quote, in the quote's paragraph.

    A verb with no subject of its own that is coordinated with another narration verb ("stood up
    and said") in the same paragraph takes the subject of the verb it is conjoined to.
    """
    seen = {verb.start}
    while True:
        for child in verb.children:
            if (
                child.dep == SPEAKER_RELATION
                and not start <= child.start < end
                and not _in_any_quote(child.start, quote_of_token)
                and not _crosses_paragraph(paragraphs, child.start, start, end)
            ):
                return child
        head = verb.get(Metadata.HEAD, None)
        if (
            verb.dep != COORDINATION_RELATION
            or not isinstance(head, int)
            or not 0 <= head < len(tokens)
            or head in seen
            or _in_any_quote(head, quote_of_token)
            or _crosses_paragraph(paragraphs, head, start, end)
        ):
            return None
        seen.add(head)
        verb = tokens[head]


def find_quote_speaker(
    tokens: Sequence[TextAnnotation],
    start: int,
    end: int,
    speech_verbs: Set[str],
    quote_of_token: QuoteMap | None = None,
    paragraphs: Sequence[int] | None = None,
) -> TextAnnotation | None:
    """Return the subject token of the speech verb that the quoted span `[start, end)` depends on.

    The quote is attributed when one of its non-punctuation tokens has a dependency head outside
    the quote that is a speech verb; the speaker is that verb's active subject outside the quote.
    Both the verb and its speaker must be in narration: a verb or subject inside any other quote
    never attributes this one, nor does a verb or subject in another paragraph. `quote_of_token`
    (`quote_span_by_token(tokens)`) and `paragraphs` (`paragraph_ids(tokens)`) are computed if omitted.
    """
    if quote_of_token is None:
        quote_of_token = quote_span_by_token(tokens)
    if paragraphs is None:
        paragraphs = paragraph_ids(tokens)
    found = _quote_speech_verb(tokens, start, end, speech_verbs, quote_of_token, paragraphs)
    return None if found is None else found[0]


def _quote_speech_verb(
    tokens: Sequence[TextAnnotation],
    start: int,
    end: int,
    speech_verbs: Set[str],
    quote_of_token: QuoteMap,
    paragraphs: Sequence[int],
) -> tuple[TextAnnotation, TextAnnotation] | None:
    """Return the `(speaker, speech verb)` that the quote `[start, end)` depends on, as for `find_quote_speaker`."""
    for tok in tokens[start:end]:
        head = tok.get(Metadata.HEAD, None)
        if not isinstance(head, int) or not 0 <= head < len(tokens) or start <= head < end:
            continue
        if tok.dep == "punct":
            continue
        verb = tokens[head]
        if verb.value != "VERB" or verb.lemma not in speech_verbs or _in_any_quote(head, quote_of_token):
            continue
        if _crosses_paragraph(paragraphs, head, start, end):
            continue
        speaker = _verb_speaker(tokens, verb, start, end, quote_of_token, paragraphs)
        if speaker is not None:
            return speaker, verb
    return None


def find_following_speaker(
    tokens: Sequence[TextAnnotation],
    start: int,
    end: int,
    speech_verbs: Set[str],
    quote_of_token: QuoteMap | None = None,
    paragraphs: Sequence[int] | None = None,
) -> TextAnnotation | None:
    """Return the speaker of a quote `[start, end)` that spaCy split from its trailing attribution.

    Handles `"Will I win?" Boris Johnson asked.`: when the sentence starting right after the
    closing quote mark is rooted in a speech verb with no clausal complement of its own, the
    quote is attributed to that verb's active subject. The root verb and its speaker must be in
    narration in the quote's paragraph, never inside another quote. `quote_of_token` and
    `paragraphs` are computed if omitted.
    """
    if quote_of_token is None:
        quote_of_token = quote_span_by_token(tokens)
    if paragraphs is None:
        paragraphs = paragraph_ids(tokens)
    found = _following_speech_verb(tokens, start, end, speech_verbs, quote_of_token, paragraphs)
    return None if found is None else found[0]


def _following_speech_verb(
    tokens: Sequence[TextAnnotation],
    start: int,
    end: int,
    speech_verbs: Set[str],
    quote_of_token: QuoteMap,
    paragraphs: Sequence[int],
) -> tuple[TextAnnotation, TextAnnotation] | None:
    """Return the `(speaker, speech verb)` of a trailing attribution sentence, as for `find_following_speaker`."""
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
    if _crosses_paragraph(paragraphs, root.start, start, end):
        return None
    if any(child.dep in CLAUSAL_COMPLEMENT_RELATIONS for child in root.children):
        return None
    speaker = _verb_speaker(tokens, root, start, end, quote_of_token, paragraphs)
    return None if speaker is None else (speaker, root)


def _verb_addressee(
    verb: TextAnnotation,
    start: int,
    end: int,
    quote_of_token: QuoteMap,
    paragraphs: Sequence[int],
    person_titles: Set[str],
) -> TextAnnotation | None:
    """Return the direct object of speech `verb` when it names a person, as the addressee of the quote `[start, end)`.

    The object must be in narration, outside every quote, in the quote's paragraph, and be a name,
    a PERSON entity, one of `person_titles` (lowercase), or a personal object pronoun (`him`, not `it`;
    a proper noun such as the place `US` is not a pronoun).
    """
    for child in verb.children:
        if (
            child.dep == ADDRESSEE_RELATION
            and not start <= child.start < end
            and not _in_any_quote(child.start, quote_of_token)
            and not _crosses_paragraph(paragraphs, child.start, start, end)
            and (
                (child.value == "PRON" and child.content.lower() in PERSONAL_OBJECT_PRONOUNS)
                or is_person_label_head(child, person_titles)
            )
        ):
            return child
    return None


def find_attribution_phrase_speakers(
    tokens: Sequence[TextAnnotation],
    attribution_phrases: Set[str],
    quote_of_token: QuoteMap | None = None,
    paragraphs: Sequence[int] | None = None,
) -> dict[tuple[int, int], TextAnnotation]:
    """Map each quote span `[start, end)` to the speaker an attribution phrase attached to it names.

    Handles `According to Boris Johnson, "I never lied."`: a narration phrase from
    `attribution_phrases` (lowercase, matched on token content) whose first token depends on a
    token inside a quote names the speaker as the object of the phrase's final preposition. The
    phrase and its object must be in narration in the quote's paragraph. The first phrase in
    document order wins. One pass over the document serves every quote.
    """
    phrases = [words for phrase in attribution_phrases if (words := phrase.split())]
    if not phrases:
        return {}
    if quote_of_token is None:
        quote_of_token = quote_span_by_token(tokens)
    if paragraphs is None:
        paragraphs = paragraph_ids(tokens)
    speakers: dict[tuple[int, int], TextAnnotation] = {}
    for idx, tok in enumerate(tokens):
        head = tok.get(Metadata.HEAD, None)
        if not isinstance(head, int) or not _in_any_quote(head, quote_of_token) or _in_any_quote(idx, quote_of_token):
            continue
        span = quote_of_token[head]
        if span is None or span in speakers:
            continue
        start, end = span
        for words in phrases:
            last = idx + len(words) - 1
            if last >= len(tokens) or [t.content.lower() for t in tokens[idx : last + 1]] != words:
                continue
            if any(_crosses_paragraph(paragraphs, j, start, end) for j in range(idx, last + 1)):
                continue
            for child in tokens[last].children:
                if (
                    child.dep == PREPOSITIONAL_OBJECT_RELATION
                    and not _in_any_quote(child.start, quote_of_token)
                    and not _crosses_paragraph(paragraphs, child.start, start, end)
                ):
                    speakers[span] = child
                    break
            if span in speakers:
                break
    return speakers


def is_person_label_head(head: TextAnnotation, person_titles: Set[str]) -> bool:
    """Whether `head` names a person: a proper noun, a PERSON entity, or a person title.

    Used for the head of a colon label (`Johnson:`), a speech verb's direct object (the addressee
    in `told the minister`) and a transcript speaker label. A head whose entity type is a place,
    date, time or quantity (`London:`, `Monday:`) never names a person.
    """
    if head.get(Metadata.ENT_TYPE, None) in NON_PERSON_ENT_TYPES:
        return False
    return (
        head.value == "PROPN"
        or head.get(Metadata.ENT_TYPE, None) == "PERSON"
        or head.lemma.lower() in person_titles
        or head.content.lower() in person_titles
    )


def find_colon_label_speaker(
    tokens: Sequence[TextAnnotation],
    start: int,
    person_titles: Set[str] = frozenset(),
    paragraphs: Sequence[int] | None = None,
) -> TextAnnotation | None:
    """Return the speaker named by a label before a colon, as in `Johnson: "I never lied."`.

    The quote must open right after the colon, and every token from the start of the colon's
    sentence (or paragraph) to the colon must belong to a single noun phrase with no verb, so a
    clause such as `He had one message:` names no speaker. The label's head noun is the speaker
    when it is a name or one of `person_titles` (lowercase), so `Update:` names no speaker.
    """
    colon = start - 2
    if colon < 1 or tokens[colon].content != ":":
        return None
    if paragraphs is None:
        paragraphs = paragraph_ids(tokens)
    sentence = tokens[colon].sentence_index
    first = colon
    while first > 0 and tokens[first - 1].sentence_index == sentence and paragraphs[first - 1] == paragraphs[colon]:
        first -= 1
    label = tokens[first:colon]
    if not label or any(tok.value not in SPEAKER_LABEL_TAGS for tok in label):
        return None
    heads = [
        tok for tok in label if (head := tok.get(Metadata.HEAD, None)) == tok.start or head not in range(first, colon)
    ]
    if len(heads) != 1 or heads[0].value not in SPEAKER_LABEL_HEAD_TAGS:
        return None
    if not is_person_label_head(heads[0], person_titles):
        return None
    return heads[0]


def _split_quote_speaker(
    tokens: Sequence[TextAnnotation],
    first: tuple[int, int],
    second: tuple[int, int],
    speech_verbs: Set[str],
    quote_of_token: QuoteMap,
    paragraphs: Sequence[int],
    person_titles: Set[str],
) -> tuple[TextAnnotation, TextAnnotation | None] | None:
    """Return the `(speaker, addressee)` named by the attribution splitting one quote in two.

    Handles `"I," he said, "think we should go."`: the narration between the two quotes is one
    clause in a single paragraph with a speech verb and its subject, and the first quote does
    not end a sentence. The narration must not hold a ";", another subject, or a clause the
    speech verb reports (`he said that ...`). Returns that verb's active subject and its person
    direct object, if any.
    """
    (first_start, first_end), (second_start, _) = first, second
    if first_end == first_start or tokens[first_end - 1].content in SENTENCE_FINAL_PUNCTUATION:
        return None
    narration_range = range(first_end + 1, second_start - 1)
    narration = tokens[narration_range.start : narration_range.stop]
    if paragraphs[first_end] != paragraphs[second_start - 1] or any(
        tok.content in SENTENCE_FINAL_PUNCTUATION or tok.content == ";" for tok in narration
    ):
        return None
    for verb in narration:
        if verb.value != "VERB" or verb.lemma not in speech_verbs:
            continue
        speaker = _verb_speaker(tokens, verb, first_start, first_end, quote_of_token, paragraphs)
        if speaker is None:
            continue
        if any(tok.dep == SPEAKER_RELATION and tok.start != speaker.start for tok in narration):
            return None
        if any(child.dep in CLAUSAL_COMPLEMENT_RELATIONS and child.start in narration_range for child in verb.children):
            return None
        return speaker, _verb_addressee(verb, first_start, first_end, quote_of_token, paragraphs, person_titles)
    return None


def _inherits_speaker(
    tokens: Sequence[TextAnnotation],
    previous: tuple[int, int],
    current: tuple[int, int],
    speaker: TextAnnotation,
    paragraphs: Sequence[int],
) -> bool:
    """Whether quote `current` carries on `previous`'s `speaker` as a follow-on quote.

    `current` must open in the sentence of `previous`'s closing mark or the next one, in the same
    paragraph, and the narration between them must not introduce a subject other than `speaker`
    (as in `Boris Johnson said "yes," and Keir Starmer laughed, "I agree."`). When `speaker` comes
    from a trailing attribution sentence (`"Will I win?" Boris Johnson asked.`), the next sentence
    is counted from the speaker's sentence.
    """
    (_, previous_end), (start, _) = previous, current
    anchor = tokens[previous_end].sentence_index
    if previous_end < speaker.start < start:
        anchor = max(anchor, speaker.sentence_index)
    if tokens[start - 1].sentence_index - anchor > 1 or paragraphs[previous_end] != paragraphs[start - 1]:
        return False
    return not any(
        tok.dep == SPEAKER_RELATION and tok.start != speaker.start for tok in tokens[previous_end : start - 1]
    )


def _direct_attribution(
    tokens: Sequence[TextAnnotation],
    start: int,
    end: int,
    speech_verbs: Set[str],
    person_titles: Set[str],
    phrase_speakers: dict[tuple[int, int], TextAnnotation],
    quote_of_token: QuoteMap,
    paragraphs: Sequence[int],
) -> tuple[TextAnnotation | None, TextAnnotation | None]:
    """Return the `(speaker, addressee)` that the narration around the quote `[start, end)` names.

    Only a speech verb names an addressee; an attribution phrase or a colon label never does.
    """
    found = _quote_speech_verb(tokens, start, end, speech_verbs, quote_of_token, paragraphs)
    if found is None:
        found = _following_speech_verb(tokens, start, end, speech_verbs, quote_of_token, paragraphs)
    if found is not None:
        speaker, verb = found
        return speaker, _verb_addressee(verb, start, end, quote_of_token, paragraphs, person_titles)
    speaker = phrase_speakers.get((start, end))
    if speaker is None:
        speaker = find_colon_label_speaker(tokens, start, person_titles, paragraphs)
    return speaker, None


def find_attributed_quotes(
    tokens: Sequence[TextAnnotation],
    speech_verbs: Set[str],
    attribution_phrases: Set[str] = frozenset(),
    person_titles: Set[str] = frozenset(),
) -> list[AttributedQuote]:
    """Return every quoted span in `tokens` attributed to a speaker, with its addressee if named.

    A quote is attributed by its own narration first; then both halves of a split quote take
    the speaker and addressee of the attribution between them; then an unattributed quote straight
    after an attributed one, in the same or next sentence and the same paragraph with no other
    subject in between, takes that quote's speaker and addressee. `person_titles` (lowercase) are
    the titles a colon label may name a speaker by and a speech verb's object may name an addressee by.
    """
    spans = find_quote_spans(tokens)
    quote_of_token = _map_quote_spans(len(tokens), spans)
    paragraphs = paragraph_ids(tokens)
    phrase_speakers = find_attribution_phrase_speakers(tokens, attribution_phrases, quote_of_token, paragraphs)
    attributions = [
        _direct_attribution(
            tokens, start, end, speech_verbs, person_titles, phrase_speakers, quote_of_token, paragraphs
        )
        for start, end in spans
    ]
    for idx in range(1, len(spans)):
        split = _split_quote_speaker(
            tokens, spans[idx - 1], spans[idx], speech_verbs, quote_of_token, paragraphs, person_titles
        )
        if split is not None:
            for quote_idx in (idx - 1, idx):
                if attributions[quote_idx][0] is None:
                    attributions[quote_idx] = split
    for idx in range(1, len(spans)):
        previous_speaker = attributions[idx - 1][0]
        if (
            attributions[idx][0] is None
            and previous_speaker is not None
            and _inherits_speaker(tokens, spans[idx - 1], spans[idx], previous_speaker, paragraphs)
        ):
            attributions[idx] = attributions[idx - 1]
    return [
        AttributedQuote(start=start, end=end, speaker=speaker, addressee=addressee)
        for (start, end), (speaker, addressee) in zip(spans, attributions, strict=True)
        if speaker is not None
    ]
