"""Story 105: quotes in common news forms are credited to their speaker without an adjacent speech verb.

Covers "according to" attribution, colon labels, split quotes, follow-on quotes in the same paragraph,
multi-paragraph quotes, and speech verbs coordinated with another verb by "and".

Link assertions first check the surface form of every token index they use, so a tokenization shift
fails loudly instead of letting a link assertion pass vacuously.
"""

import pytest

from lang3s.nlp.pipeline.coref._hobbs import HobbsCoref
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import Document, Metadata

BORIS = "BORIS JOHNSON"
JOHNSON = "JOHNSON"
STARMER = "KEIR STARMER"
PRIME_MINISTER = "THE PRIME MINISTER"

Link = tuple[int, str, int, str]


def _parsed_doc(text: str) -> Document:
    doc = Document.create_text_document(
        document_id="doc1",
        document_title="Test Document",
        text_content=text,
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
    return doc


def _coref_doc(text: str) -> Document:
    doc = _parsed_doc(text)
    HobbsCoref().perform_coref(doc)
    return doc


def _links(text: str, expected_tokens: dict[int, str]) -> list[Link]:
    """Raw pronoun links as (pronoun start, pronoun text, antecedent start, antecedent text)."""
    doc = _parsed_doc(text)
    tokens = doc.text.tokens
    for idx, content in expected_tokens.items():
        assert idx < len(tokens), f"token index {idx} out of range for {text!r}"
        assert tokens[idx].content == content, f"token {idx} is {tokens[idx].content!r}, expected {content!r}"
    return [
        (pron.start, pron.text, ante.start, ante.text)
        for pron, ante, _ in HobbsCoref().resolve_document_pronouns(doc)
        if ante is not None
    ]


def _linked(links: list[Link], pronoun_start: int, antecedent_start: int) -> bool:
    return any(p == pronoun_start and a == antecedent_start for p, _, a, _ in links)


def _coref_texts(doc: Document, content: str) -> list[str | None]:
    """COREF_TEXT of every token whose content equals ``content``, in document order."""
    return [
        tok.get(Metadata.COREF_TEXT) for sent in doc.text.sentences for tok in sent.tokens if tok.content == content
    ]


def _single_coref_text(doc: Document, content: str) -> str | None:
    values = _coref_texts(doc, content)
    assert len(values) == 1, f"expected exactly one token {content!r}, found {len(values)}"
    return values[0]


# --------------------------------------------------------------------------------------------------
# AC1: "According to" names the speaker.
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "speaker"),
    [
        ('According to Boris Johnson, "I never lied."', BORIS),
        ('According to the prime minister, "I never lied."', PRIME_MINISTER),
    ],
)
def test_ac1_according_to_names_the_speaker(text: str, speaker: str):
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == speaker


def test_ac1_according_to_links_i_to_the_named_speaker():
    links = _links('According to Boris Johnson, "I never lied."', {0: "According", 2: "Boris", 6: "I"})
    assert _linked(links, 6, 2)


# Guard (AC1): a fronted prepositional phrase that is not an attribution phrase names no speaker.
@pytest.mark.parametrize(
    "text",
    [
        'Unlike Boris Johnson, "I never lied."',
        'Next to Boris Johnson, "I never lied."',
    ],
)
def test_ac1_guard_non_attribution_prepositional_phrase_names_no_speaker(text: str):
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") is None


# --------------------------------------------------------------------------------------------------
# AC2: a name followed by a colon names the speaker.
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "speaker"),
    [
        ('Johnson: "I never lied"', JOHNSON),
        ('Johnson: "I never lied."', JOHNSON),
        ('Boris Johnson: "I never lied."', BORIS),
    ],
)
def test_ac2_colon_label_names_the_speaker(text: str, speaker: str):
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == speaker


def test_ac2_colon_label_links_i_to_the_label():
    links = _links('Johnson: "I never lied"', {0: "Johnson", 1: ":", 3: "I"})
    assert _linked(links, 3, 0)


# Guard (AC2): a clause with its own verb before the colon is not a speaker label.
@pytest.mark.parametrize(
    "text",
    [
        'He had one message: "I never lied."',
        'The minister had a plan: "I will resign."',
    ],
)
def test_ac2_guard_clause_before_colon_is_not_a_speaker_label(text: str):
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") is None


# --------------------------------------------------------------------------------------------------
# AC3: both parts of a split quote get the same speaker.
# --------------------------------------------------------------------------------------------------


def test_ac3_split_quote_i_links_to_the_interrupting_pronoun_speaker():
    # With no earlier noun phrase, "he" has no antecedent of its own, so "I" resolves to "he".
    text = '"I," he said, "think we should go."'
    links = _links(text, {1: "I", 4: "he", 5: "said"})
    assert _linked(links, 1, 4)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == "HE"


def test_ac3_split_quote_i_resolves_to_antecedent_of_he():
    text = 'Boris Johnson paused. "I," he said, "think we should go."'
    links = _links(text, {0: "Boris", 5: "I", 8: "he", 9: "said"})
    assert _linked(links, 8, 0)  # precondition: "he" resolves to Boris Johnson
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == BORIS


def test_ac3_split_quote_with_named_speaker():
    doc = _coref_doc('"I," Boris Johnson said, "think we should go."')
    assert _single_coref_text(doc, "I") == BORIS


# Guard (AC3): a first quote ending in sentence-final punctuation is not the first half of a split
# quote, so it does not take the speaker of the quote that follows the attribution.
def test_ac3_guard_sentence_final_first_quote_is_not_split():
    text = '"I am done." Boris Johnson said, "You should go home."'
    _links(text, {1: "I", 4: ".", 5: '"', 6: "Boris"})
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") is None


# --------------------------------------------------------------------------------------------------
# AC4: an unattributed quote straight after an attributed quote, in the same paragraph, takes its speaker.
# --------------------------------------------------------------------------------------------------

FOLLOW_ON = '"I am tired," Johnson said. "My team needs a rest."'


def test_ac4_follow_on_quote_takes_previous_speaker():
    doc = _coref_doc(FOLLOW_ON)
    assert _single_coref_text(doc, "I") == JOHNSON
    assert _single_coref_text(doc, "My") == JOHNSON


def test_ac4_follow_on_quote_links_to_speaker_not_to_first_quote_i():
    links = _links(FOLLOW_ON, {1: "I", 6: "Johnson", 10: "My"})
    assert _linked(links, 10, 6)
    assert not _linked(links, 10, 1)


# Guard (AC4): after a paragraph break the unattributed quote gets no speaker.
def test_ac4_guard_paragraph_break_stops_inheritance():
    text = '"I am tired," Johnson said.\n\n"My team needs a rest."'
    links = _links(text, {1: "I", 6: "Johnson", 9: "\n\n", 11: "My"})
    assert not _linked(links, 11, 6)
    assert not _linked(links, 11, 1)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == JOHNSON
    assert _single_coref_text(doc, "My") is None


# Guard (AC4): a paragraph break also stops speaker search when the parser attaches the next quote's
# verb to the earlier speech verb (spaCy parses "needs" as a ccomp of "said" here).
def test_ac4_guard_paragraph_break_stops_speaker_search_across_parse_attachment():
    text = 'Boris Johnson said: "I am tired."\n\n"My team needs a rest."'
    links = _links(text, {0: "Boris", 2: "said", 5: "I", 10: "\n\n", 12: "My"})
    assert _linked(links, 5, 0)
    assert not _linked(links, 12, 0)
    assert not _linked(links, 12, 5)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == BORIS
    assert _single_coref_text(doc, "My") is None


# Guard (AC4): first-person plurals in a follow-on quote never resolve to the singular speaker.
@pytest.mark.parametrize(
    ("text", "plurals"),
    [
        ('"I am tired," Johnson said. "We need a rest."', ("We",)),
        ('"I am tired," Johnson said. "We need a rest. Our team is tired."', ("We", "Our")),
    ],
)
def test_ac4_guard_follow_on_plurals_never_resolve_to_speaker(text: str, plurals: tuple[str, ...]):
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == JOHNSON
    for plural in plurals:
        assert _single_coref_text(doc, plural) != JOHNSON


def test_ac4_guard_follow_on_plural_has_no_link_to_speaker():
    links = _links('"I am tired," Johnson said. "We need a rest."', {6: "Johnson", 10: "We"})
    assert not _linked(links, 10, 6)


# --------------------------------------------------------------------------------------------------
# AC5: a quote running over several paragraphs counts as one quote with one speaker.
# --------------------------------------------------------------------------------------------------


def test_ac5_two_paragraph_quote_has_one_speaker():
    text = 'Boris Johnson said: "I am tired.\n\n"My team needs a rest."'
    _links(text, {0: "Boris", 4: '"', 5: "I", 9: "\n\n", 10: '"', 11: "My", 17: '"'})
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == BORIS
    assert _single_coref_text(doc, "My") == BORIS


def test_ac5_three_paragraph_quote_has_one_speaker():
    text = 'Boris Johnson said: "I am tired.\n\n"My team needs a rest.\n\n"Give me a break."'
    _links(text, {5: "I", 9: "\n\n", 10: '"', 11: "My", 17: "\n\n", 18: '"', 20: "me", 24: '"'})
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == BORIS
    assert _single_coref_text(doc, "My") == BORIS
    assert _single_coref_text(doc, "me") == BORIS


# --------------------------------------------------------------------------------------------------
# AC6: a speech verb joined to another verb by "and" takes that verb's subject as the speaker.
# --------------------------------------------------------------------------------------------------


def test_ac6_coordinated_speech_verb_takes_shared_subject():
    text = 'Boris Johnson stood up and said, "I will not resign."'
    links = _links(text, {0: "Boris", 2: "stood", 4: "and", 5: "said", 8: "I"})
    assert _linked(links, 8, 0)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == BORIS


# Guard (AC6): a coordinated verb that is not a speech verb names no speaker.
def test_ac6_guard_coordinated_non_speech_verb_names_no_speaker():
    doc = _coref_doc('Boris Johnson stood up and laughed, "I will not resign."')
    assert _single_coref_text(doc, "I") is None


# Guard (AC6): a coordinated speech verb with its own subject keeps that subject as the speaker.
def test_ac6_guard_coordinated_speech_verb_with_own_subject():
    text = 'Boris Johnson stood up and Keir Starmer said, "I will not resign."'
    links = _links(text, {0: "Boris", 5: "Keir", 7: "said", 10: "I"})
    assert _linked(links, 10, 5)
    assert not _linked(links, 10, 0)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == STARMER


# --------------------------------------------------------------------------------------------------
# Review additions: regression tests and coverage gaps found in independent review.
# --------------------------------------------------------------------------------------------------


# AC1 wiring: attribution phrases come from the language object, not a hard-coded list.
def test_ac1_attribution_phrases_come_from_language_object(monkeypatch: pytest.MonkeyPatch):
    from lang3s.nlp.language import English

    monkeypatch.setattr(English, "attribution_phrases", property(lambda self: frozenset({"next to"})), raising=False)

    next_to = _coref_doc('Next to Boris Johnson, "I never lied."')
    assert _single_coref_text(next_to, "I") == BORIS

    according_to = _coref_doc('According to Boris Johnson, "I never lied."')
    assert _single_coref_text(according_to, "I") is None


# AC1: a trailing "according to" phrase after the quote names the speaker.
def test_ac1_trailing_according_to_names_the_speaker():
    text = '"I never lied," according to Boris Johnson.'
    links = _links(text, {1: "I", 6: "according", 8: "Boris"})
    assert _linked(links, 1, 8)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == BORIS


# AC1 precedence: a speech verb's subject beats a fronted "according to" phrase.
def test_ac1_speech_verb_subject_takes_precedence_over_according_to():
    text = 'According to Boris Johnson, Keir Starmer said, "I never lied."'
    links = _links(text, {0: "According", 2: "Boris", 5: "Keir", 7: "said", 10: "I"})
    assert _linked(links, 10, 5)
    assert not _linked(links, 10, 2)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == STARMER


# AC1/AC4/AC6: speaker search never crosses a paragraph break.
@pytest.mark.parametrize(
    ("text", "expected_tokens", "pronoun", "speaker"),
    [
        ('Boris Johnson\n\nsaid, "I will not resign."', {0: "Boris", 2: "\n\n", 3: "said", 6: "I"}, 6, 0),
        (
            'Boris Johnson stood up\n\nand said, "I will not resign."',
            {0: "Boris", 2: "stood", 4: "\n\n", 5: "and", 6: "said", 9: "I"},
            9,
            0,
        ),
        ('"I never lied," according to\n\nBoris Johnson.', {1: "I", 6: "according", 8: "\n\n", 9: "Boris"}, 1, 9),
    ],
)
def test_guard_paragraph_break_is_never_crossed_to_find_a_speaker(
    text: str, expected_tokens: dict[int, str], pronoun: int, speaker: int
):
    links = _links(text, expected_tokens)
    assert not _linked(links, pronoun, speaker)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") is None


# AC3 guard: the second part of a split quote must belong to the same attribution, not a later clause.
def test_ac3_guard_split_quote_does_not_cross_into_another_speakers_clause():
    text = '"I am tired," Boris Johnson said, and Keir Starmer laughed, "I agree."'
    links = _links(text, {1: "I", 6: "Boris", 8: "said", 11: "Keir", 13: "laughed", 16: "I"})
    assert _linked(links, 1, 6)
    assert not _linked(links, 16, 6)
    assert not _linked(links, 16, 11)
    doc = _coref_doc(text)
    assert _coref_texts(doc, "I") == [BORIS, None]


def test_ac3_guard_first_quote_does_not_take_a_later_clauses_speaker():
    text = '"I am tired," Boris Johnson laughed, and Keir Starmer said, "I agree."'
    links = _links(text, {1: "I", 6: "Boris", 8: "laughed", 11: "Keir", 13: "said", 16: "I"})
    assert _linked(links, 16, 11)
    assert not _linked(links, 1, 11)
    assert not _linked(links, 1, 6)
    doc = _coref_doc(text)
    assert _coref_texts(doc, "I") == [None, STARMER]


def test_ac3_guard_reported_speech_between_quotes_is_not_a_split_quote():
    text = '"Yes," Boris Johnson said that the report was wrong, "I never lied."'
    links = _links(text, {1: "Yes", 4: "Boris", 6: "said", 7: "that", 14: "I"})
    assert not _linked(links, 14, 4)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") is None


# AC3: pronouns in the second part of a split quote resolve like the first part.
def test_ac3_split_quote_second_part_my_resolves_like_i():
    text = '"I," he said, "think my plan will work."'
    links = _links(text, {1: "I", 4: "he", 9: "my"})
    assert _linked(links, 9, 4)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == "HE"
    assert _single_coref_text(doc, "my") == "HE"


def test_ac3_split_quote_second_part_my_resolves_to_antecedent_of_he():
    text = 'Boris Johnson paused. "I," he said, "think my plan will work."'
    links = _links(text, {0: "Boris", 5: "I", 8: "he", 13: "my"})
    assert _linked(links, 13, 0)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "my") == BORIS


def test_ac3_split_quote_singular_in_second_part_after_plural_first_part():
    text = '"We should go," Boris Johnson said, "because I am tired."'
    links = _links(text, {1: "We", 6: "Boris", 8: "said", 12: "I"})
    assert _linked(links, 12, 6)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == BORIS


# AC4: a follow-on quote inherits the speaker even when the attributed quote ends in "?" or "!".
@pytest.mark.parametrize(
    ("text", "expected_tokens"),
    [
        ('"Will I win?" Boris Johnson asked. "My team needs a rest."', {2: "I", 4: "?", 6: "Boris", 11: "My"}),
        ('"I am sorry!" Boris Johnson shouted. "My team needs a rest."', {1: "I", 4: "!", 6: "Boris", 11: "My"}),
    ],
)
def test_ac4_follow_on_after_question_or_exclamation_takes_previous_speaker(text: str, expected_tokens: dict[int, str]):
    links = _links(text, expected_tokens)
    assert _linked(links, 11, 6)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == BORIS
    assert _single_coref_text(doc, "My") == BORIS


# AC4 guard: a line break between the quotes means the second quote is not straight after the first,
# so it does not inherit the speaker.
def test_ac4_guard_single_newline_stops_inheritance():
    text = '"I am tired," Johnson said.\n"My team needs a rest."'
    links = _links(text, {1: "I", 6: "Johnson", 9: "\n", 11: "My"})
    assert not _linked(links, 11, 6)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == JOHNSON
    assert _single_coref_text(doc, "My") is None


# AC4 guard: narration between the quotes means the second quote is not straight after the first.
def test_ac4_guard_intervening_narration_stops_inheritance():
    text = '"I am tired," Johnson said. He paused. "My team needs a rest."'
    links = _links(text, {1: "I", 6: "Johnson", 9: "He", 13: "My"})
    assert not _linked(links, 13, 6)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "My") is None


# AC2 guard: a colon label must be a name or a person title, not a generic word.
@pytest.mark.parametrize("label", ["Update", "Quote"])
def test_ac2_guard_non_person_colon_label_names_no_speaker(label: str):
    text = f'{label}: "I never lied."'
    links = _links(text, {0: label, 1: ":", 3: "I"})
    assert not _linked(links, 3, 0)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") is None


def test_ac2_person_title_colon_label_names_the_speaker():
    text = 'The prime minister: "I never lied."'
    links = _links(text, {0: "The", 2: "minister", 3: ":", 5: "I"})
    assert _linked(links, 5, 0)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == PRIME_MINISTER


# AC5: a multi-paragraph quote with a trailing attribution has one speaker.
def test_ac5_multi_paragraph_quote_with_trailing_attribution():
    text = '"I am tired.\n\n"My team needs a rest," Boris Johnson said.'
    links = _links(text, {1: "I", 5: "\n\n", 6: '"', 7: "My", 13: '"', 14: "Boris", 16: "said"})
    assert _linked(links, 1, 14)
    assert _linked(links, 7, 14)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == BORIS
    assert _single_coref_text(doc, "My") == BORIS


# AC5: curly quotes work the same way for multi-paragraph quotes.
def test_ac5_multi_paragraph_quote_with_curly_quotes():
    text = "Boris Johnson said: “I am tired.\n\n“My team needs a rest.”"
    _links(text, {0: "Boris", 4: "“", 5: "I", 9: "\n\n", 10: "“", 11: "My", 17: "”"})
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == BORIS
    assert _single_coref_text(doc, "My") == BORIS
