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

from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import Document, Metadata, TextAnnotation

BORIS = "BORIS JOHNSON"
STARMER = "KEIR STARMER"

# Surface forms of pronoun mentions; an unresolved pronoun may share its cluster only with later pronouns
PRONOUNS = frozenset(
    {
        *("i", "me", "my", "mine", "myself", "we", "us", "our", "ours", "ourselves"),
        *("you", "your", "yours", "yourself", "yourselves"),
        *("he", "him", "his", "himself", "she", "her", "hers", "herself", "it", "its", "itself"),
        *("they", "them", "their", "theirs", "themselves"),
    }
)


def _indices(doc: Document, content: str) -> list[int]:
    """Index of every token whose content equals ``content``, in document order."""
    return [idx for idx, tok in enumerate(doc.text.tokens) if tok.content == content]


def _token_index(doc: Document, pronoun: int | str) -> int:
    """``pronoun`` when it is a token index, else the index of the only token whose content is ``pronoun``."""
    if isinstance(pronoun, int):
        return pronoun
    indices = _indices(doc, pronoun)
    assert len(indices) == 1, f"expected exactly one token {pronoun!r}, found {len(indices)}"
    return indices[0]


def _cluster_ids(doc: Document) -> set[str]:
    """The id of every predicted cluster (the id of its canonical entity)."""
    return {coref_id for entity in doc.text.entities if (coref_id := entity.get(Metadata.COREF))}


def _members(doc: Document, cluster_id: str) -> list[TextAnnotation]:
    """The entity annotations of one cluster: its canonical entity and every entity stamped with its id."""
    return sorted(
        (e for e in doc.text.entities if e.id == cluster_id or e.get(Metadata.COREF) == cluster_id),
        key=lambda e: (e.start, e.end),
    )


def _cluster_of(doc: Document, idx: int) -> str | None:
    """The cluster of the one-token mention at ``idx`` (a stamped pronoun token or a one-token canonical entity)."""
    stamp = doc.text.tokens[idx].get(Metadata.COREF)
    if stamp:
        return stamp
    ids = _cluster_ids(doc)
    for entity in doc.text.entities:
        if (entity.start, entity.end) == (idx, idx + 1):
            if entity.get(Metadata.COREF):
                return entity.get(Metadata.COREF)
            if entity.id in ids:
                return entity.id
    return None


def _clusters_starting_at(doc: Document, idx: int) -> set[str]:
    """The clusters of every clustered mention whose span starts at token ``idx``."""
    ids = _cluster_ids(doc)
    found = {stamp} if (stamp := doc.text.tokens[idx].get(Metadata.COREF)) else set()
    for entity in doc.text.entities:
        if entity.start != idx:
            continue
        if entity.get(Metadata.COREF):
            found.add(entity.get(Metadata.COREF))
        elif entity.id in ids:
            found.add(entity.id)
    return found


def _describe(doc: Document) -> str:
    clusters = [
        "[" + ", ".join(f"{e.start}:{e.content!r}" for e in _members(doc, cluster_id)) + "]"
        for cluster_id in sorted(_cluster_ids(doc))
    ]
    return "; ".join(clusters) or "no clusters"


def _shares_cluster(doc: Document, idx: int, antecedent: int | str) -> bool:
    cluster_id = _cluster_of(doc, idx)
    if cluster_id is None:
        return False
    if isinstance(antecedent, int):
        return cluster_id in _clusters_starting_at(doc, antecedent)
    return any(e.content.upper() == antecedent for e in _members(doc, cluster_id))


def _assert_in_cluster_with(doc: Document, pronoun: int | str, antecedent: int | str) -> None:
    """The pronoun is in one cluster with the mention starting at token ``antecedent`` / with that upper-cased text."""
    idx = _token_index(doc, pronoun)
    assert _shares_cluster(doc, idx, antecedent), (
        f"token {idx} {doc.text.tokens[idx].content!r} is not in a cluster with {antecedent!r}; clusters: "
        f"{_describe(doc)}"
    )


def _assert_not_in_cluster_with(doc: Document, pronoun: int | str, antecedent: int | str) -> None:
    idx = _token_index(doc, pronoun)
    assert not _shares_cluster(doc, idx, antecedent), (
        f"token {idx} {doc.text.tokens[idx].content!r} is in a cluster with {antecedent!r}; clusters: {_describe(doc)}"
    )


def _assert_unresolved(doc: Document, pronoun: int | str) -> None:
    """The pronoun has no antecedent: its cluster, if any, holds only itself and later pronouns."""
    idx = _token_index(doc, pronoun)
    cluster_id = _cluster_of(doc, idx)
    if cluster_id is None:
        return
    antecedents = [
        e
        for e in _members(doc, cluster_id)
        if not (e.start <= idx < e.end) and (e.start < idx or e.content.lower() not in PRONOUNS)
    ]
    assert not antecedents, (
        f"token {idx} {doc.text.tokens[idx].content!r} is resolved to "
        f"{[(e.start, e.content) for e in antecedents]}; clusters: {_describe(doc)}"
    )


def _parsed_doc(text: str) -> Document:
    doc = Document.create_text_document(
        document_id="doc1",
        document_title="Test Document",
        text_content=text,
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
    return doc


def _coref_doc(text: str, expected_tokens: dict[int, str] | None = None) -> Document:
    """Parse ``text``, check the surface form of every token index a test uses, and run the hybrid pipeline.

    ``expected_tokens`` maps each token index a test asserts on to its expected surface form, so a
    tokenization shift fails loudly instead of letting a cluster assertion pass vacuously.
    """
    doc = _parsed_doc(text)
    tokens = doc.text.tokens
    for idx, content in (expected_tokens or {}).items():
        assert idx < len(tokens), f"token index {idx} out of range for {text!r}"
        assert tokens[idx].content == content, f"token {idx} is {tokens[idx].content!r}, expected {content!r}"
    HybridCorefPipeline().run(doc)
    return doc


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
