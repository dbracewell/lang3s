"""Story 104: each speaker's first-person pronouns stay with that speaker.

A first-person pronoun never takes a first-person pronoun from a different quote, or from outside
any quote, as its antecedent (and the reverse). First-person pronouns outside quotes keep linking
to each other as before.

Story 137: every scenario runs through ``HybridCorefPipeline.run`` and asserts cluster membership. A pronoun is
"linked" to a mention when both are members of one predicted cluster; a pronoun is "unresolved" when its cluster (if
any) holds no earlier mention and no non-pronoun mention. Where a scenario expects two pronouns to both join the
speaker's cluster, the old "never directly through the other pronoun" check has no cluster equivalent and is dropped.
"""

import pytest
from quote_coref_helpers import (
    assert_in_cluster_with as _assert_in_cluster_with,
)
from quote_coref_helpers import (
    assert_not_in_cluster_with as _assert_not_in_cluster_with,
)
from quote_coref_helpers import (
    assert_unresolved as _assert_unresolved,
)
from quote_coref_helpers import (
    coref_doc as _coref_doc,
)
from quote_coref_helpers import (
    indices as _indices,
)

BORIS = "BORIS JOHNSON"
STARMER = "KEIR STARMER"


# --------------------------------------------------------------------------------------------------
# AC1: two speakers' quoted "I" resolve to their own speakers and never to each other.
# --------------------------------------------------------------------------------------------------

TWO_SPEAKERS = '"I will win," said Boris Johnson. "I disagree," replied Keir Starmer.'


def test_ac1_each_speaker_keeps_own_i():
    doc = _coref_doc(TWO_SPEAKERS)
    first, second = _indices(doc, "I")
    _assert_in_cluster_with(doc, first, BORIS)
    _assert_in_cluster_with(doc, second, STARMER)
    _assert_not_in_cluster_with(doc, first, STARMER)
    _assert_not_in_cluster_with(doc, second, BORIS)


def test_ac1_two_speakers_i_never_link_to_each_other():
    doc = _coref_doc(TWO_SPEAKERS, {1: "I", 11: "I"})
    _assert_not_in_cluster_with(doc, 11, 1)
    _assert_not_in_cluster_with(doc, 1, 11)


# --------------------------------------------------------------------------------------------------
# AC2: a quoted first-person pronoun never takes one from a different quote, even with no speaker.
# --------------------------------------------------------------------------------------------------

UNATTRIBUTED_SECOND_QUOTE = '"I will win," said Boris Johnson. "I am not so sure."'


# Story 105 AC4 supersedes this story's original expectation: an unattributed quote straight after an
# attributed quote in the same paragraph takes that quote's speaker.
def test_ac2_unattributed_second_quote_i_inherits_speaker_not_first_quote_i():
    doc = _coref_doc(UNATTRIBUTED_SECOND_QUOTE, {1: "I", 7: "Boris", 11: "I"})
    _assert_in_cluster_with(doc, 11, 7)
    _assert_in_cluster_with(doc, 1, BORIS)  # the first quote keeps its speaker
    _assert_in_cluster_with(doc, 11, BORIS)  # story 105 AC4: same paragraph, so the follow-on quote inherits it


# Guard (story 105 AC4): a paragraph break between the quotes keeps the second "I" unresolved.
def test_ac2_guard_paragraph_break_second_quote_i_stays_unresolved():
    text = '"I will win," said Boris Johnson.\n\n"I am not so sure."'
    doc = _coref_doc(text, {1: "I", 7: "Boris", 10: "\n\n", 12: "I"})
    _assert_not_in_cluster_with(doc, 12, 1)
    _assert_not_in_cluster_with(doc, 12, 7)
    _assert_in_cluster_with(doc, 1, BORIS)
    _assert_unresolved(doc, 12)


# Human-approved scope: first-person plurals are first-person pronouns too.
UNATTRIBUTED_SECOND_QUOTE_PLURAL = '"We will win," said Boris Johnson. "We are not so sure."'


def test_ac2_plural_second_quote_we_does_not_link_to_first_quote_we():
    doc = _coref_doc(UNATTRIBUTED_SECOND_QUOTE_PLURAL, {1: "We", 11: "We"})
    _assert_not_in_cluster_with(doc, 11, 1)
    _assert_not_in_cluster_with(doc, 1, 11)


def test_ac2_plural_second_quote_we_is_not_pointed_at_first_quote():
    doc = _coref_doc(UNATTRIBUTED_SECOND_QUOTE_PLURAL)
    indices = _indices(doc, "We")
    assert len(indices) == 2
    _assert_unresolved(doc, indices[1])


# Guard (AC2): within one quote, first-person pronouns still resolve together to the speaker.
def test_ac2_guard_same_quote_singular_still_resolves_to_speaker():
    doc = _coref_doc('"I lost my keys," said Boris Johnson.')
    _assert_in_cluster_with(doc, "I", BORIS)
    _assert_in_cluster_with(doc, "my", BORIS)


# Guard (AC2): within one quote, a plural possessive still links to the plural subject.
def test_ac2_guard_same_quote_plural_still_links():
    doc = _coref_doc('"We lost our keys," said Boris Johnson.', {1: "We", 3: "our"})
    _assert_in_cluster_with(doc, 3, 1)


# Guard (AC2): the same speaker named in two quotes keeps both "I"s.
def test_ac2_guard_same_speaker_across_two_quotes():
    doc = _coref_doc('"I will win," said Boris Johnson. "I am sure," he added.')
    indices = _indices(doc, "I")
    assert len(indices) == 2
    for idx in indices:
        _assert_in_cluster_with(doc, idx, BORIS)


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
    doc = _coref_doc(text, {1: "I", 7: "I"})
    _assert_not_in_cluster_with(doc, 7, 1)
    _assert_not_in_cluster_with(doc, 1, 7)


# Regression (AC2): an adjacent, unattributed second quote inherits the first quote's speaker (story 105 AC4,
# same paragraph).
def test_ac2_adjacent_unattributed_quote_inherits_speaker_not_first_quote_i():
    text = 'Boris Johnson told reporters: "I said so," "I disagree."'
    doc = _coref_doc(text, {0: "Boris", 6: "I", 12: "I"})
    _assert_in_cluster_with(doc, 6, 0)
    _assert_in_cluster_with(doc, 12, 0)
    _assert_in_cluster_with(doc, 6, BORIS)
    _assert_in_cluster_with(doc, 12, BORIS)


# Guard (AC2): curly quotes behave like straight quotes. Story 105 AC4: the follow-on quote in the
# same paragraph inherits the speaker.
def test_ac2_guard_curly_unattributed_second_quote():
    text = "“I will win,” said Boris Johnson. “I am not so sure.”"
    doc = _coref_doc(text, {1: "I", 7: "Boris", 11: "I"})
    _assert_in_cluster_with(doc, 11, 7)
    _assert_in_cluster_with(doc, 1, BORIS)
    _assert_in_cluster_with(doc, 11, BORIS)


# Guard (AC2): each adjacent quote's possessive links to its own quote's "I", never across quotes.
def test_ac2_guard_adjacent_quotes_possessives_stay_in_own_quote():
    doc = _coref_doc('"I lost my keys." "I found my wallet."', {1: "I", 3: "my", 8: "I", 10: "my"})
    _assert_in_cluster_with(doc, 3, 1)
    _assert_in_cluster_with(doc, 10, 8)
    _assert_not_in_cluster_with(doc, 3, 8)
    _assert_not_in_cluster_with(doc, 10, 1)


# --------------------------------------------------------------------------------------------------
# AC3: first-person pronouns outside any quote still resolve to each other.
# --------------------------------------------------------------------------------------------------


def test_ac3_unquoted_my_still_resolves_to_unquoted_i():
    doc = _coref_doc("I moved to London in 2010. My flat was small.", {0: "I", 7: "My"})
    _assert_in_cluster_with(doc, 7, 0)
    _assert_in_cluster_with(doc, "My", "I")


# Guard (AC3/AC4): an unquoted "My" links back to the unquoted "I" past an intervening attributed quote.
def test_ac3_guard_unquoted_my_skips_intervening_quote():
    text = 'I moved to London. "I will win," said Boris Johnson. My flat was small.'
    doc = _coref_doc(text, {0: "I", 6: "I", 12: "Boris", 15: "My"})
    _assert_in_cluster_with(doc, 15, 0)
    _assert_not_in_cluster_with(doc, 15, 6)
    _assert_in_cluster_with(doc, 6, 12)
    _assert_unresolved(doc, 0)
    _assert_not_in_cluster_with(doc, 0, BORIS)
    _assert_in_cluster_with(doc, 6, BORIS)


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
    doc = _coref_doc(text, {pronoun_start: pronoun, antecedent_start: antecedent})
    _assert_not_in_cluster_with(doc, pronoun_start, antecedent_start)
    _assert_not_in_cluster_with(doc, antecedent_start, pronoun_start)


def test_ac4_unquoted_i_is_not_credited_to_quoted_speaker():
    doc = _coref_doc('"I will win," said Boris Johnson. I doubt it.')
    indices = _indices(doc, "I")
    assert len(indices) == 2
    _assert_in_cluster_with(doc, indices[0], BORIS)
    _assert_not_in_cluster_with(doc, indices[1], BORIS)
    _assert_unresolved(doc, indices[1])  # neither the quoted speaker nor the quoted "I"


@pytest.mark.parametrize(
    ("text", "pronoun"),
    [
        ('"I will win." I doubt it.', "I"),
        ('I moved to London. "My flat is small."', "My"),
        ('"We will win." We doubt it.', "We"),
        ('We moved to London. "Our flat is small."', "Our"),
    ],
)
def test_ac4_cross_boundary_pronoun_is_unresolved(text: str, pronoun: str):
    doc = _coref_doc(text)
    # The pronoun after the boundary is the last occurrence of its surface form; it has no valid antecedent.
    _assert_unresolved(doc, _indices(doc, pronoun)[-1])
