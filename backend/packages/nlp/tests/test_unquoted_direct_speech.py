"""Story 106: "I" in direct speech written without quote marks resolves to the speaker.

Covers fronted direct speech (the reported clause before the speech verb), indirect speech after the verb,
and transcript speaker labels (a name followed by a colon at the start of a line, applying to that line only).

Link assertions first check the surface form of every token index they use, so a tokenization shift
fails loudly instead of letting a link assertion pass vacuously.
"""

import pytest

from lang3s.nlp.pipeline.coref._hobbs import HobbsCoref
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import Document, Metadata

BORIS = "BORIS JOHNSON"
JOHNSON = "JOHNSON"
STARMER = "STARMER"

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


def _check_tokens(doc: Document, text: str, expected_tokens: dict[int, str]) -> None:
    tokens = doc.text.tokens
    for idx, content in expected_tokens.items():
        assert idx < len(tokens), f"token index {idx} out of range for {text!r}"
        assert tokens[idx].content == content, f"token {idx} is {tokens[idx].content!r}, expected {content!r}"


def _links(text: str, expected_tokens: dict[int, str]) -> list[Link]:
    """Raw pronoun links as (pronoun start, pronoun text, antecedent start, antecedent text)."""
    doc = _parsed_doc(text)
    _check_tokens(doc, text, expected_tokens)
    return [
        (pron.start, pron.text, ante.start, ante.text)
        for pron, ante, _ in HobbsCoref().resolve_document_pronouns(doc)
        if ante is not None
    ]


def _linked(links: list[Link], pronoun_start: int, antecedent_start: int) -> bool:
    return any(p == pronoun_start and a == antecedent_start for p, _, a, _ in links)


def _coref_texts_at(text: str, expected_tokens: dict[int, str]) -> dict[int, str | None]:
    """COREF_TEXT of each checked token index after ``perform_coref``."""
    doc = _coref_doc(text)
    _check_tokens(doc, text, expected_tokens)
    return {idx: doc.text.tokens[idx].get(Metadata.COREF_TEXT) for idx in expected_tokens}


# --------------------------------------------------------------------------------------------------
# AC1: a reported clause before the speech verb is direct speech.
# --------------------------------------------------------------------------------------------------

FRONTED = "I'm not resigning, Boris Johnson told the BBC."


def test_ac1_fronted_direct_speech_i_resolves_to_speaker():
    texts = _coref_texts_at(FRONTED, {0: "I", 5: "Boris", 7: "told"})
    assert texts[0] == BORIS


def test_ac1_fronted_direct_speech_links_i_to_speaker():
    links = _links(FRONTED, {0: "I", 5: "Boris", 6: "Johnson", 7: "told"})
    assert _linked(links, 0, 5)


NARRATOR_THEN_FRONTED = "I met him. I'm not resigning, Boris Johnson told the BBC."


# AC1 with story 104 isolation: the unquoted speech span behaves like a quote.
def test_ac1_fronted_speech_after_narrator_i_resolves_to_speaker():
    texts = _coref_texts_at(NARRATOR_THEN_FRONTED, {0: "I", 4: "I", 9: "Boris", 11: "told"})
    assert texts[4] == BORIS
    assert texts[0] is None


def test_ac1_fronted_speech_i_is_isolated_from_narrator_i():
    links = _links(NARRATOR_THEN_FRONTED, {0: "I", 4: "I", 9: "Boris", 11: "told"})
    assert _linked(links, 4, 9)
    assert not _linked(links, 4, 0)
    assert not _linked(links, 0, 9)


# --------------------------------------------------------------------------------------------------
# AC2: an unquoted reported clause after the speech verb is indirect speech (guards, pass today).
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "tokens", "i_idx"),
    [
        ("Boris Johnson said I was wrong.", {0: "Boris", 2: "said", 3: "I"}, 3),
        ("Boris Johnson told the BBC I'm not resigning.", {0: "Boris", 2: "told", 5: "I"}, 5),
    ],
)
def test_ac2_indirect_speech_i_does_not_resolve_to_speaker(text: str, tokens: dict[int, str], i_idx: int):
    texts = _coref_texts_at(text, tokens)
    assert texts[i_idx] is None
    links = _links(text, tokens)
    assert not _linked(links, i_idx, 0)


# --------------------------------------------------------------------------------------------------
# AC3: a transcript speaker label at the start of a line names the speaker.
# --------------------------------------------------------------------------------------------------

LABEL = "JOHNSON: I think we should leave."


def test_ac3_transcript_label_names_the_speaker():
    texts = _coref_texts_at(LABEL, {0: "JOHNSON", 1: ":", 2: "I"})
    assert texts[2] == JOHNSON


def test_ac3_transcript_label_links_i_to_the_label():
    links = _links(LABEL, {0: "JOHNSON", 1: ":", 2: "I"})
    assert _linked(links, 2, 0)


# Guard (AC3): a label that is not at the start of a line names no speaker.
def test_ac3_guard_label_not_at_line_start_names_no_speaker():
    texts = _coref_texts_at("Yesterday JOHNSON: I agree.", {0: "Yesterday", 1: "JOHNSON", 2: ":", 3: "I"})
    assert texts[3] is None


# --------------------------------------------------------------------------------------------------
# AC4: a transcript label applies only to its own line.
# --------------------------------------------------------------------------------------------------

TWO_LINES = "JOHNSON: I agree.\nSTARMER: I do not."
TWO_LINES_TOKENS = {0: "JOHNSON", 1: ":", 2: "I", 5: "\n", 6: "STARMER", 7: ":", 8: "I"}


def test_ac4_each_line_takes_its_own_label():
    texts = _coref_texts_at(TWO_LINES, TWO_LINES_TOKENS)
    assert texts[2] == JOHNSON
    assert texts[8] == STARMER


def test_ac4_second_line_i_links_to_its_label_not_to_first_i():
    links = _links(TWO_LINES, TWO_LINES_TOKENS)
    assert _linked(links, 2, 0)
    assert _linked(links, 8, 6)
    assert not _linked(links, 8, 2)


THREE_LINES = "JOHNSON: I agree.\nSTARMER: I do not.\nJOHNSON: I insist."
THREE_LINES_TOKENS = {0: "JOHNSON", 2: "I", 6: "STARMER", 8: "I", 12: "\n", 13: "JOHNSON", 14: ":", 15: "I"}


def test_ac4_three_lines_each_take_their_own_label():
    texts = _coref_texts_at(THREE_LINES, THREE_LINES_TOKENS)
    assert texts[2] == JOHNSON
    assert texts[8] == STARMER
    assert texts[15] == JOHNSON


def test_ac4_three_lines_third_i_not_linked_to_other_speaker():
    links = _links(THREE_LINES, THREE_LINES_TOKENS)
    assert not _linked(links, 15, 8)
    assert not _linked(links, 15, 6)


NARRATION_BETWEEN = "JOHNSON: I agree.\nThe hearing paused.\nSTARMER: I do not."
NARRATION_BETWEEN_TOKENS = {0: "JOHNSON", 2: "I", 6: "The", 10: "\n", 11: "STARMER", 12: ":", 13: "I"}


def test_ac4_narration_line_between_labels():
    texts = _coref_texts_at(NARRATION_BETWEEN, NARRATION_BETWEEN_TOKENS)
    assert texts[2] == JOHNSON
    assert texts[13] == STARMER
    links = _links(NARRATION_BETWEEN, NARRATION_BETWEEN_TOKENS)
    assert not _linked(links, 13, 2)


LABEL_THEN_NARRATOR = "JOHNSON: I agree.\nI left the room."
LABEL_THEN_NARRATOR_TOKENS = {0: "JOHNSON", 2: "I", 5: "\n", 6: "I", 7: "left"}


# Guard (AC4): the label does not carry onto the next, unlabelled line, and the narrator's "I" there
# is isolated from the labelled speech.
def test_ac4_label_does_not_carry_to_next_unlabelled_line():
    texts = _coref_texts_at(LABEL_THEN_NARRATOR, LABEL_THEN_NARRATOR_TOKENS)
    assert texts[2] == JOHNSON
    assert texts[6] is None
    links = _links(LABEL_THEN_NARRATOR, LABEL_THEN_NARRATOR_TOKENS)
    assert not _linked(links, 6, 0)
    assert not _linked(links, 6, 2)


# --------------------------------------------------------------------------------------------------
# AC5: a capitalised non-name word before a colon creates no speaker and no coreference (guards).
# --------------------------------------------------------------------------------------------------


def test_ac5_note_colon_creates_no_coreference():
    text = "Note: the vote is tomorrow."
    doc = _parsed_doc(text)
    _check_tokens(doc, text, {0: "Note", 1: ":"})
    entities_before = len(doc.text.entities)
    HobbsCoref().perform_coref(doc)
    assert all(tok.get(Metadata.COREF_TEXT) is None for tok in doc.text.tokens)
    assert all(tok.get(Metadata.COREF) is None for tok in doc.text.tokens)
    assert len(doc.text.entities) == entities_before
    assert all(ent.get(Metadata.COREF) is None for ent in doc.text.entities)


def test_ac5_note_colon_before_first_person_names_no_speaker():
    text = "Note: I will be late."
    texts = _coref_texts_at(text, {0: "Note", 1: ":", 2: "I"})
    assert texts[2] is None
    assert _links(text, {0: "Note", 2: "I"}) == []


# --------------------------------------------------------------------------------------------------
# Review regressions (story 106 independent review): AC1 fronted speech.
# --------------------------------------------------------------------------------------------------


# AC1/AC2: a fronted clause opened by a complementizer is indirect speech, so its "I" is the narrator's.
def test_review_fronted_that_clause_is_indirect_speech():
    text = "That I was wrong, Boris Johnson admitted."
    tokens = {0: "That", 1: "I", 4: ",", 5: "Boris", 7: "admitted"}
    texts = _coref_texts_at(text, tokens)
    assert texts[1] is None
    assert not _linked(_links(text, tokens), 1, 5)


# AC1: fronted speech must end at the comma directly before its attribution, not across a paragraph break.
def test_review_fronted_speech_does_not_cross_paragraph_break():
    text = "I'm not resigning,\n\nBoris Johnson told the BBC."
    tokens = {0: "I", 4: ",", 5: "\n\n", 6: "Boris", 8: "told"}
    texts = _coref_texts_at(text, tokens)
    assert texts[0] is None
    assert not _linked(_links(text, tokens), 0, 6)


# AC1: a quoted subject token is not a clean speaker mention; "I" is never attributed to the quote mark.
def test_review_fronted_speech_not_attributed_to_quoted_subject_token():
    text = 'I\'m not resigning, "Boris" told the BBC.'
    tokens = {0: "I", 4: ",", 5: '"', 6: "Boris", 7: '"', 8: "told"}
    texts = _coref_texts_at(text, tokens)
    assert texts[0] is None or '"' not in texts[0]
    assert not _linked(_links(text, tokens), 0, 5)


# AC1: an inverted attribution ("..., said Boris Johnson.") still names the speaker.
def test_review_fronted_speech_with_inverted_attribution():
    text = "I'm not resigning, said Boris Johnson."
    tokens = {0: "I", 4: ",", 5: "said", 6: "Boris", 7: "Johnson"}
    texts = _coref_texts_at(text, tokens)
    assert texts[0] == BORIS
    assert _linked(_links(text, tokens), 0, 6)


# AC1 gap: the narrator's "I" in the sentence after fronted speech is neither the speaker nor the quoted "I".
def test_gap_narrator_i_after_fronted_speech_is_isolated():
    text = "I'm not resigning, Boris Johnson told the BBC. I doubt it."
    tokens = {0: "I", 5: "Boris", 7: "told", 11: "I", 12: "doubt"}
    texts = _coref_texts_at(text, tokens)
    assert texts[0] == BORIS
    assert texts[11] is None
    links = _links(text, tokens)
    assert not _linked(links, 11, 0)
    assert not _linked(links, 11, 5)


# AC1 gap: other first-person singular forms in fronted speech resolve to the speaker.
@pytest.mark.parametrize(
    ("text", "tokens", "pron_idx"),
    [
        ("Give me a break, Boris Johnson told the BBC.", {0: "Give", 1: "me", 4: ",", 5: "Boris", 7: "told"}, 1),
        ("My team is tired, Boris Johnson told the BBC.", {0: "My", 4: ",", 5: "Boris", 7: "told"}, 0),
    ],
)
def test_gap_fronted_speech_first_person_forms_resolve_to_speaker(text: str, tokens: dict[int, str], pron_idx: int):
    texts = _coref_texts_at(text, tokens)
    assert texts[pron_idx] == BORIS
    assert _linked(_links(text, tokens), pron_idx, 5)


# AC1 gap: first-person plural in fronted speech never resolves to the speaker, nor to a later narrator "We".
def test_gap_fronted_speech_plural_we_not_linked():
    text = "We will win, Boris Johnson told the BBC. We doubt it."
    tokens = {0: "We", 3: ",", 4: "Boris", 6: "told", 10: "We"}
    texts = _coref_texts_at(text, tokens)
    assert texts[0] is None
    assert texts[10] is None
    links = _links(text, tokens)
    assert not _linked(links, 0, 4)
    assert not _linked(links, 10, 4)
    assert not _linked(links, 10, 0)


# AC1 gap: a pronoun speaker passes on its own antecedent to the fronted "I".
def test_gap_fronted_speech_pronoun_speaker():
    text = "Boris Johnson paused. I'm not resigning, he told the BBC."
    tokens = {0: "Boris", 4: "I", 8: ",", 9: "he", 10: "told"}
    texts = _coref_texts_at(text, tokens)
    assert texts[4] == BORIS
    assert texts[9] == BORIS


# AC2 gap: in indirect speech after a narrator sentence, "I" is the narrator, not the reporting subject.
def test_gap_indirect_speech_i_links_to_narrator_not_speaker():
    text = "I met him. Boris Johnson said I was wrong."
    tokens = {0: "I", 4: "Boris", 6: "said", 7: "I"}
    texts = _coref_texts_at(text, tokens)
    assert texts[7] == "I"
    links = _links(text, tokens)
    assert _linked(links, 7, 0)
    assert not _linked(links, 7, 4)


# --------------------------------------------------------------------------------------------------
# Review regressions and gaps: AC3-AC5 transcript labels.
# --------------------------------------------------------------------------------------------------


# AC3: a quoted word later in a labelled line does not cancel the label.
def test_review_label_line_with_inner_quoted_word():
    text = 'JOHNSON: I never used the word "resign".'
    tokens = {0: "JOHNSON", 1: ":", 2: "I", 7: '"', 8: "resign"}
    texts = _coref_texts_at(text, tokens)
    assert texts[2] == JOHNSON
    assert _linked(_links(text, tokens), 2, 0)


# AC3 gap: the label covers the rest of its line, across spaCy sentence boundaries.
def test_gap_label_covers_later_sentence_on_same_line():
    text = "JOHNSON: I agree. My team is ready."
    tokens = {0: "JOHNSON", 1: ":", 2: "I", 5: "My"}
    texts = _coref_texts_at(text, tokens)
    assert texts[2] == JOHNSON
    assert texts[5] == JOHNSON


# AC3 gap: multi-word labels name the whole speaker.
@pytest.mark.parametrize(
    ("text", "tokens", "i_idx", "speaker"),
    [
        ("BORIS JOHNSON: I think we should leave.", {0: "BORIS", 1: "JOHNSON", 2: ":", 3: "I"}, 3, BORIS),
        (
            "The prime minister: I think we should leave.",
            {0: "The", 2: "minister", 3: ":", 4: "I"},
            4,
            "THE PRIME MINISTER",
        ),
    ],
)
def test_gap_multi_word_label_names_speaker(text: str, tokens: dict[int, str], i_idx: int, speaker: str):
    texts = _coref_texts_at(text, tokens)
    assert texts[i_idx] == speaker
    assert _linked(_links(text, tokens), i_idx, 0)


# AC3 gap: plural "we" in labelled speech is not the speaker.
def test_gap_label_plural_we_not_speaker():
    text = LABEL
    tokens = {0: "JOHNSON", 2: "I", 4: "we"}
    texts = _coref_texts_at(text, tokens)
    assert texts[4] is None
    assert not _linked(_links(text, tokens), 4, 0)


# AC4 gap: plural "We" on two labelled lines are not linked to each other or to either label.
def test_gap_label_lines_plural_we_no_cross_link():
    text = "JOHNSON: We agree.\nSTARMER: We do not."
    tokens = {0: "JOHNSON", 2: "We", 5: "\n", 6: "STARMER", 8: "We"}
    texts = _coref_texts_at(text, tokens)
    assert texts[2] is None
    assert texts[8] is None
    assert _links(text, tokens) == []


# AC5: a proper-noun place or date before a colon is not a speaker.
@pytest.mark.parametrize("label", ["London", "Monday"])
def test_review_place_or_date_label_names_no_speaker(label: str):
    text = f"{label}: I arrived today."
    tokens = {0: label, 1: ":", 2: "I", 3: "arrived"}
    texts = _coref_texts_at(text, tokens)
    assert texts[2] is None
    assert _links(text, tokens) == []


# AC5 gap: other non-name labels create no speaker.
@pytest.mark.parametrize(
    ("text", "tokens"),
    [
        ("Update: I will be late.", {0: "Update", 1: ":", 2: "I"}),
        ("Warning: the vote is tomorrow.", {0: "Warning", 1: ":"}),
        ("NOTE: I will be late.", {0: "NOTE", 1: ":", 2: "I"}),
    ],
)
def test_gap_non_name_labels_create_no_coreference(text: str, tokens: dict[int, str]):
    doc = _coref_doc(text)
    _check_tokens(doc, text, tokens)
    assert all(tok.get(Metadata.COREF_TEXT) is None for tok in doc.text.tokens)
    assert _links(text, tokens) == []
