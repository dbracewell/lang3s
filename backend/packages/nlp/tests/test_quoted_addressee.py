"""Story 107: quoted second-person pronouns resolve to the person addressed by the speech verb."""

import pytest

from lang3s.nlp.language import get_language
from lang3s.nlp.pipeline.coref._hobbs import HobbsCoref
from lang3s.nlp.pipeline.coref._quotes import find_attributed_quotes
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import Document, Metadata

BORIS = "BORIS JOHNSON"
KEIR = "KEIR STARMER"
TOLD_KEIR = '"You are wrong," Boris Johnson told Keir Starmer.'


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


def _coref_texts(doc: Document, content: str) -> list[str | None]:
    """COREF_TEXT of every token whose content equals ``content``, in document order."""
    return [
        tok.get(Metadata.COREF_TEXT) for sent in doc.text.sentences for tok in sent.tokens if tok.content == content
    ]


def _single_coref_text(doc: Document, content: str) -> str | None:
    values = _coref_texts(doc, content)
    assert len(values) == 1, f"expected exactly one token {content!r}, found {len(values)}"
    return values[0]


def _addressees(text: str) -> list[tuple[str, str | None]]:
    """(speaker, addressee) token contents of every attributed quote in `text`, in document order."""
    doc = _parsed_doc(text)
    language = get_language("en")
    quotes = find_attributed_quotes(
        doc.text.tokens, language.speech_verbs, language.attribution_phrases, language.common_person_titles
    )
    return [
        (quote.speaker.content, None if quote.addressee is None else quote.addressee.content)
        for quote in sorted(quotes, key=lambda q: q.start)
    ]


# --------------------------------------------------------------------------------------------------
# AC1: the direct object of the speech verb is the addressee.
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        # addressee after the quote
        TOLD_KEIR,
        # addressee before the quote
        'Boris Johnson told Keir Starmer, "You are wrong."',
    ],
)
def test_ac1_quoted_you_resolves_to_direct_object(text: str):
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "You") == KEIR


def test_ac1_find_attributed_quotes_records_direct_object_as_addressee():
    assert _addressees(TOLD_KEIR) == [("Johnson", "Starmer")]


def test_ac1_person_title_direct_object_is_addressee():
    doc = _coref_doc('"You did it yourself," Boris Johnson told the minister.')
    assert _single_coref_text(doc, "You") == "THE MINISTER"
    assert _single_coref_text(doc, "yourself") == "THE MINISTER"


# A pronoun addressee passes on its own antecedent.
@pytest.mark.parametrize(
    ("text", "pronoun"),
    [
        ('Keir Starmer arrived. "You are late," Boris Johnson told him.', "You"),
        ('Keir Starmer arrived. "Do it yourself," Boris Johnson told him.', "yourself"),
    ],
)
def test_ac1_pronoun_addressee_resolves_to_its_antecedent(text: str, pronoun: str):
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "him") == KEIR  # precondition: the addressee pronoun resolves
    assert _single_coref_text(doc, pronoun) == KEIR


# A quote split by its attribution shares the addressee: spaCy roots this sentence in the second
# half's "are", so that half is attributed only through the split.
def test_ac1_split_quote_shares_addressee():
    text = '"You," Boris Johnson told Keir Starmer, "are wrong."'
    assert _addressees(text) == [("Johnson", "Starmer"), ("Johnson", "Starmer")]
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "You") == KEIR


def test_ac1_both_halves_of_interrupted_quote_resolve_to_addressee():
    text = '"You are wrong," Boris Johnson told Keir Starmer, "and you know it."'
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "You") == KEIR
    assert _single_coref_text(doc, "you") == KEIR


# A follow-on quote that inherits the speaker also inherits the addressee.
@pytest.mark.parametrize(
    ("text", "pronoun"),
    [
        ('"You are wrong," Boris Johnson told Keir Starmer. "You always are."', "You"),
        ('"You are wrong," Boris Johnson told Keir Starmer. "Do it yourself."', "yourself"),
    ],
)
def test_ac1_follow_on_quote_inherits_addressee(text: str, pronoun: str):
    assert _addressees(text) == [("Johnson", "Starmer"), ("Johnson", "Starmer")]
    doc = _coref_doc(text)
    assert _coref_texts(doc, pronoun)[-1] == KEIR


# --------------------------------------------------------------------------------------------------
# AC2: you, your, yours and yourself inside a quote with an addressee all resolve to the addressee.
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "pronoun"),
    [
        (TOLD_KEIR, "You"),
        ('"Your plan fails," Boris Johnson told Keir Starmer.', "Your"),
        ('"The plan is yours," Boris Johnson told Keir Starmer.', "yours"),
        ('"Do it yourself," Boris Johnson told Keir Starmer.', "yourself"),
        ('"You did it yourself," Boris Johnson told Keir Starmer.', "You"),
        ('"You did it yourself," Boris Johnson told Keir Starmer.', "yourself"),
    ],
)
def test_ac2_second_person_singular_forms_resolve_to_addressee(text: str, pronoun: str):
    doc = _coref_doc(text)
    assert _single_coref_text(doc, pronoun) == KEIR


def test_ac2_all_forms_in_one_quote_resolve_to_addressee():
    doc = _coref_doc('"Your plan and yours fail; do it yourself," Boris Johnson told Keir Starmer.')
    for pronoun in ("Your", "yours", "yourself"):
        assert _single_coref_text(doc, pronoun) == KEIR, pronoun


# --------------------------------------------------------------------------------------------------
# AC3: a quote with no addressee leaves you unresolved, and you never resolves to the speaker.
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        '"You never know," said Boris Johnson.',
        '"You never know," Boris Johnson said.',
    ],
)
def test_ac3_quote_without_addressee_leaves_you_unresolved(text: str):
    assert _addressees(text) == [("Johnson", None)]
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "You") is None


@pytest.mark.parametrize(
    "text",
    [
        # speech verb with no object
        '"You did it yourself," Boris Johnson said.',
        # colon label
        'Boris Johnson: "You did it yourself."',
        # attribution phrase
        'According to Boris Johnson, "You did it yourself."',
        # non-person objects
        '"You did it yourself," Boris Johnson added a comment.',
        '"Did you do it yourself?" Boris Johnson asked the question.',
    ],
)
def test_ac3_no_addressee_gives_second_person_no_coreference(text: str):
    assert [addressee for _, addressee in _addressees(text)] == [None]
    doc = _coref_doc(text)
    second_person = [t for p in ("You", "you", "yourself") for t in _coref_texts(doc, p)]
    assert second_person, "precondition: the quote contains second-person pronouns"
    assert all(value is None for value in second_person), second_person


@pytest.mark.parametrize(
    "text",
    [
        TOLD_KEIR,
        '"You never know," said Boris Johnson.',
        '"You did it yourself," Boris Johnson said.',
        'Boris Johnson arrived late. "You did it yourself," he said.',
    ],
)
def test_ac3_quoted_you_never_resolves_to_speaker(text: str):
    doc = _coref_doc(text)
    second_person = [(p, value) for p in ("You", "yourself") for value in _coref_texts(doc, p)]
    assert second_person, "precondition: the text contains second-person pronouns"
    for pronoun, value in second_person:
        assert value != BORIS, pronoun


# --------------------------------------------------------------------------------------------------
# AC4: you outside any quote keeps today's behaviour.
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "pronoun", "expected"),
    [
        ("Keir Starmer met Boris Johnson. You know what happened next.", "You", None),
        ("Keir Starmer met Boris Johnson. You did it yourself.", "You", None),
        ("Keir Starmer met Boris Johnson. You did it yourself.", "yourself", "YOU"),
        ("Boris Johnson told Keir Starmer that you never know.", "you", None),
    ],
)
def test_ac4_unquoted_you_keeps_todays_behaviour(text: str, pronoun: str, expected: str | None):
    doc = _coref_doc(text)
    assert _single_coref_text(doc, pronoun) == expected


# --------------------------------------------------------------------------------------------------
# Review fixes.
# --------------------------------------------------------------------------------------------------


# AC3: a colon label names a speaker, so the colon-label case above is attributed rather than vacuous.
def test_ac3_colon_label_case_is_attributed_by_colon_label():
    assert _addressees('Boris Johnson: "You did it yourself."') == [("Johnson", None)]


# AC4: a second-person pronoun never takes an antecedent from a different quote or across a quote
# boundary, so narration you does not pick up a quoted you (or its addressee) and vice versa.
def test_ac4_unquoted_your_after_a_quote_does_not_link_into_the_quote():
    doc = _coref_doc('"You lost your keys," Boris Johnson told Keir Starmer. Your plan worked.')
    assert _single_coref_text(doc, "You") == KEIR
    assert _single_coref_text(doc, "your") == KEIR
    assert _single_coref_text(doc, "Your") is None


def test_ac4_quoted_you_does_not_link_to_earlier_narration_you():
    doc = _coref_doc('You arrived. "You are wrong."')
    assert _coref_texts(doc, "You") == [None, None]


# AC3: a quote with no addressee leaves every second-person pronoun in it unresolved, even when the
# quote has no speaker at all or a non-speech verb follows it.
@pytest.mark.parametrize(
    "text",
    [
        '"You did it yourself."',
        '"You did it yourself," Boris Johnson laughed.',
    ],
)
def test_ac3_unattributed_quote_leaves_second_person_unresolved(text: str):
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "You") is None
    assert _single_coref_text(doc, "yourself") is None


# AC3: a quote in a new paragraph does not inherit the addressee of the previous quote, nor link its
# you to that quote's you.
def test_ac3_quote_in_next_paragraph_does_not_take_previous_addressee():
    doc = _coref_doc('"You lost your keys," Boris Johnson told Keir Starmer.\n\n"You found them."')
    assert _coref_texts(doc, "You") == [KEIR, None]
    assert _single_coref_text(doc, "your") == KEIR


# AC3: an all-caps place name that spells a pronoun ("the US") is not a person addressee.
def test_ac3_place_named_us_is_not_an_addressee():
    text = '"You are wrong," Boris Johnson told the US.'
    assert _addressees(text) == [("Johnson", None)]
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "You") is None


# AC3: an addressee that resolves to the speaker is no addressee, so you never resolves to the speaker.
@pytest.mark.parametrize(
    "text",
    [
        'Boris Johnson arrived. "I think you are wrong," he told him.',
        'Boris Johnson arrived. "You are wrong," Boris Johnson told him.',
    ],
)
def test_ac3_addressee_resolving_to_speaker_leaves_you_unresolved(text: str):
    doc = _coref_doc(text)
    second_person = [t for p in ("You", "you") for t in _coref_texts(doc, p)]
    assert len(second_person) == 1, "precondition: one second-person pronoun"
    assert second_person[0] is None


def test_ac3_first_person_still_resolves_when_addressee_is_the_speaker():
    doc = _coref_doc('Boris Johnson arrived. "I think you are wrong," he told him.')
    assert _single_coref_text(doc, "I") == BORIS


# AC4: unquoted direct speech (story 106) keeps today's behaviour: yourself links to its you.
@pytest.mark.parametrize(
    "text",
    [
        "JOHNSON: You did it yourself.",
        "You did it yourself, Boris Johnson said.",
        "You did it yourself, Boris Johnson told Keir Starmer.",
    ],
)
def test_ac4_unquoted_direct_speech_yourself_links_to_you(text: str):
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "yourself") == "YOU"


# AC1: a quote nested in unquoted direct speech resolves you to its addressee's antecedent, not to
# the addressee pronoun's surface text.
def test_ac1_quote_nested_in_unquoted_speech_resolves_you_to_addressee_antecedent():
    doc = _coref_doc('JOHNSON: Keir Starmer told me, "You are wrong."')
    assert _single_coref_text(doc, "me") == "JOHNSON"
    assert _single_coref_text(doc, "You") == "JOHNSON"


# AC1/AC2: questions, exclamations and quotes with a first-person speaker still resolve you to the addressee.
@pytest.mark.parametrize(
    ("text", "pronoun"),
    [
        ('"Are you sure?" Boris Johnson asked Keir Starmer.', "you"),
        ('"You are wrong!" Boris Johnson told Keir Starmer.', "You"),
        ('"I think you are wrong," Boris Johnson told Keir Starmer.', "you"),
    ],
)
def test_ac1_you_resolves_to_addressee_in_varied_quotes(text: str, pronoun: str):
    doc = _coref_doc(text)
    assert _single_coref_text(doc, pronoun) == KEIR


@pytest.mark.parametrize(
    ("text", "you_expected"),
    [
        ('"I think you are wrong," Boris Johnson told Keir Starmer.', KEIR),
        ('"I think you are wrong," Boris Johnson said.', None),
    ],
)
def test_ac3_first_person_resolves_to_speaker_and_you_to_addressee_only(text: str, you_expected: str | None):
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "I") == BORIS
    assert _single_coref_text(doc, "you") == you_expected


# AC2 scope: only singular forms resolve to the addressee; yourselves is left alone.
def test_ac2_plural_yourselves_is_not_resolved_to_addressee():
    doc = _coref_doc('"Do it yourselves," Boris Johnson told Keir Starmer.')
    assert _single_coref_text(doc, "yourselves") is None
