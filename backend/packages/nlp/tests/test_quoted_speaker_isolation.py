"""Story 104: each speaker's first-person pronouns stay with that speaker.

A first-person pronoun never takes a first-person pronoun from a different quote, or from outside
any quote, as its antecedent (and the reverse). First-person pronouns outside quotes keep linking
to each other as before.
"""

import pytest

from lang3s.nlp.pipeline.coref._hobbs import HobbsCoref
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import Document, Metadata

BORIS = "BORIS JOHNSON"
STARMER = "KEIR STARMER"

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
    """Raw pronoun links as (pronoun start, pronoun text, antecedent start, antecedent text).

    ``expected_tokens`` maps each token index a test asserts on to its expected surface form, so a
    tokenization shift fails loudly instead of letting a link assertion pass vacuously.
    """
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
# AC1: two speakers' quoted "I" resolve to their own speakers and never to each other.
# --------------------------------------------------------------------------------------------------

TWO_SPEAKERS = '"I will win," said Boris Johnson. "I disagree," replied Keir Starmer.'


def test_ac1_each_speaker_keeps_own_i():
    doc = _coref_doc(TWO_SPEAKERS)
    assert _coref_texts(doc, "I") == [BORIS, STARMER]


def test_ac1_two_speakers_i_never_link_to_each_other():
    links = _links(TWO_SPEAKERS, {1: "I", 11: "I"})
    assert not _linked(links, 11, 1)
    assert not _linked(links, 1, 11)


# --------------------------------------------------------------------------------------------------
# AC2: a quoted first-person pronoun never takes one from a different quote, even with no speaker.
# --------------------------------------------------------------------------------------------------

UNATTRIBUTED_SECOND_QUOTE = '"I will win," said Boris Johnson. "I am not so sure."'


def test_ac2_unattributed_second_quote_i_does_not_link_to_first_quote_i():
    links = _links(UNATTRIBUTED_SECOND_QUOTE, {1: "I", 11: "I"})
    assert not _linked(links, 11, 1)
    assert not _linked(links, 1, 11)


# Story 105 AC4 supersedes this story's original expectation: an unattributed quote straight after an
# attributed quote in the same paragraph takes that quote's speaker. It must link to the speaker
# directly, never through the first quote's "I".
def test_ac2_unattributed_second_quote_i_inherits_speaker_not_first_quote_i():
    links = _links(UNATTRIBUTED_SECOND_QUOTE, {1: "I", 7: "Boris", 11: "I"})
    assert _linked(links, 11, 7)
    assert not _linked(links, 11, 1)
    doc = _coref_doc(UNATTRIBUTED_SECOND_QUOTE)
    values = _coref_texts(doc, "I")
    assert len(values) == 2
    assert values[0] == BORIS  # the first quote keeps its speaker
    assert values[1] == BORIS  # story 105 AC4: same paragraph, so the follow-on quote inherits the speaker


# Guard (story 105 AC4): a paragraph break between the quotes keeps the second "I" unresolved.
def test_ac2_guard_paragraph_break_second_quote_i_stays_unresolved():
    text = '"I will win," said Boris Johnson.\n\n"I am not so sure."'
    links = _links(text, {1: "I", 7: "Boris", 10: "\n\n", 12: "I"})
    assert not _linked(links, 12, 1)
    assert not _linked(links, 12, 7)
    doc = _coref_doc(text)
    assert _coref_texts(doc, "I") == [BORIS, None]


# Human-approved scope: first-person plurals are first-person pronouns too.
UNATTRIBUTED_SECOND_QUOTE_PLURAL = '"We will win," said Boris Johnson. "We are not so sure."'


def test_ac2_plural_second_quote_we_does_not_link_to_first_quote_we():
    links = _links(UNATTRIBUTED_SECOND_QUOTE_PLURAL, {1: "We", 11: "We"})
    assert not _linked(links, 11, 1)
    assert not _linked(links, 1, 11)


def test_ac2_plural_second_quote_we_is_not_pointed_at_first_quote():
    doc = _coref_doc(UNATTRIBUTED_SECOND_QUOTE_PLURAL)
    values = _coref_texts(doc, "We")
    assert len(values) == 2
    assert values[1] is None


# Guard (AC2): within one quote, first-person pronouns still resolve together to the speaker.
def test_ac2_guard_same_quote_singular_still_resolves_to_speaker():
    doc = _coref_doc('"I lost my keys," said Boris Johnson.')
    assert _single_coref_text(doc, "I") == BORIS
    assert _single_coref_text(doc, "my") == BORIS


# Guard (AC2): within one quote, a plural possessive still links to the plural subject.
def test_ac2_guard_same_quote_plural_still_links():
    links = _links('"We lost our keys," said Boris Johnson.', {1: "We", 3: "our"})
    assert _linked(links, 3, 1)


# Guard (AC2): the same speaker named in two quotes keeps both "I"s.
def test_ac2_guard_same_speaker_across_two_quotes():
    doc = _coref_doc('"I will win," said Boris Johnson. "I am sure," he added.')
    assert _coref_texts(doc, "I") == [BORIS, BORIS]


# Regression (AC2): adjacent quotes. The speaker search must not take a verb or subject from inside
# another quote as the speaker, so the two quotes' "I"s never link in either direction.
@pytest.mark.parametrize(
    "text",
    [
        '"I am leaving." "I told you so."',
        '"I asked why." "I replied nothing."',
        '"I said so," "I disagree."',
    ],
)
def test_ac2_adjacent_quotes_i_never_link_to_each_other(text: str):
    links = _links(text, {1: "I", 7: "I"})
    assert not _linked(links, 7, 1)
    assert not _linked(links, 1, 7)


# Regression (AC2): an adjacent, unattributed second quote never takes a speaker through the first
# quote's "I". Story 105 AC4: it inherits the first quote's speaker directly (same paragraph).
def test_ac2_adjacent_unattributed_quote_inherits_speaker_not_first_quote_i():
    text = 'Boris Johnson told reporters: "I said so," "I disagree."'
    links = _links(text, {0: "Boris", 6: "I", 12: "I"})
    assert _linked(links, 6, 0)
    assert _linked(links, 12, 0)
    assert not _linked(links, 12, 6)
    assert not _linked(links, 6, 12)
    doc = _coref_doc(text)
    assert _coref_texts(doc, "I") == [BORIS, BORIS]


# Guard (AC2): curly quotes behave like straight quotes. Story 105 AC4: the follow-on quote in the
# same paragraph inherits the speaker, never through the first quote's "I".
def test_ac2_guard_curly_unattributed_second_quote():
    text = "“I will win,” said Boris Johnson. “I am not so sure.”"
    links = _links(text, {1: "I", 7: "Boris", 11: "I"})
    assert _linked(links, 11, 7)
    assert not _linked(links, 11, 1)
    assert not _linked(links, 1, 11)
    doc = _coref_doc(text)
    assert _coref_texts(doc, "I") == [BORIS, BORIS]


# Guard (AC2): each adjacent quote's possessive links to its own quote's "I", never across quotes.
def test_ac2_guard_adjacent_quotes_possessives_stay_in_own_quote():
    links = _links('"I lost my keys." "I found my wallet."', {1: "I", 3: "my", 8: "I", 10: "my"})
    assert _linked(links, 3, 1)
    assert _linked(links, 10, 8)
    assert not _linked(links, 3, 8)
    assert not _linked(links, 10, 1)


# --------------------------------------------------------------------------------------------------
# AC3: first-person pronouns outside any quote still resolve to each other.
# --------------------------------------------------------------------------------------------------


def test_ac3_unquoted_my_still_resolves_to_unquoted_i():
    text = "I moved to London in 2010. My flat was small."
    links = _links(text, {0: "I", 7: "My"})
    assert _linked(links, 7, 0)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "My") == "I"


# Guard (AC3/AC4): an unquoted "My" links back to the unquoted "I" past an intervening attributed quote.
def test_ac3_guard_unquoted_my_skips_intervening_quote():
    text = 'I moved to London. "I will win," said Boris Johnson. My flat was small.'
    links = _links(text, {0: "I", 6: "I", 12: "Boris", 15: "My"})
    assert _linked(links, 15, 0)
    assert not _linked(links, 15, 6)
    assert _linked(links, 6, 12)
    doc = _coref_doc(text)
    assert _single_coref_text(doc, "My") == "I"
    assert _coref_texts(doc, "I") == [None, BORIS]


# --------------------------------------------------------------------------------------------------
# AC4: first-person pronouns never link across the quote boundary, in either direction.
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "pronoun_start", "pronoun", "antecedent_start", "antecedent"),
    [
        # unquoted "I" after an attributed quote's "I"
        ('"I will win," said Boris Johnson. I doubt it.', 10, "I", 1, "I"),
        # unquoted "I" after an unattributed quote's "I"
        ('"I will win." I doubt it.', 6, "I", 1, "I"),
        # quoted "My" after an unquoted "I"
        ('I moved to London. "My flat is small."', 6, "My", 0, "I"),
        # plurals
        ('"We will win," said Boris Johnson. We doubt it.', 10, "We", 1, "We"),
        ('"We will win." We doubt it.', 6, "We", 1, "We"),
        ('We moved to London. "Our flat is small."', 6, "Our", 0, "We"),
    ],
)
def test_ac4_first_person_never_links_across_quote_boundary(
    text: str, pronoun_start: int, pronoun: str, antecedent_start: int, antecedent: str
):
    links = _links(text, {pronoun_start: pronoun, antecedent_start: antecedent})
    assert not _linked(links, pronoun_start, antecedent_start)
    assert not _linked(links, antecedent_start, pronoun_start)


def test_ac4_unquoted_i_is_not_credited_to_quoted_speaker():
    doc = _coref_doc('"I will win," said Boris Johnson. I doubt it.')
    values = _coref_texts(doc, "I")
    assert len(values) == 2
    assert values[0] == BORIS
    assert values[1] is None  # neither the quoted speaker nor the quoted "I"


@pytest.mark.parametrize(
    ("text", "pronoun"),
    [
        ('"I will win." I doubt it.', "I"),
        ('I moved to London. "My flat is small."', "My"),
        ('"We will win." We doubt it.', "We"),
        ('We moved to London. "Our flat is small."', "Our"),
    ],
)
def test_ac4_cross_boundary_pronoun_has_no_coref_text(text: str, pronoun: str):
    doc = _coref_doc(text)
    values = _coref_texts(doc, pronoun)
    # The pronoun after the boundary is the last occurrence of its surface form; it has no valid antecedent.
    assert values[-1] is None
