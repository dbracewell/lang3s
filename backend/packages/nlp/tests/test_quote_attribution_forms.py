"""Story 105: quotes in common news forms are credited to their speaker without an adjacent speech verb.

Covers "according to" attribution, colon labels, split quotes, follow-on quotes in the same paragraph,
multi-paragraph quotes, and speech verbs coordinated with another verb by "and".

Link assertions first check the surface form of every token index they use, so a tokenization shift
fails loudly instead of letting a link assertion pass vacuously.

Story 137: every scenario runs through ``HybridCorefPipeline.run`` and asserts cluster membership. A pronoun is
"linked" to a mention when both are members of one predicted cluster; a pronoun is "unresolved" when its cluster (if
any) holds no earlier mention and no non-pronoun mention.
"""

import pytest

from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import Document, Metadata, TextAnnotation

BORIS = "BORIS JOHNSON"
JOHNSON = "JOHNSON"
STARMER = "KEIR STARMER"
PRIME_MINISTER = "THE PRIME MINISTER"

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
    """Parse ``text``, check the surface form of every token index a test uses, and run the hybrid pipeline."""
    doc = _parsed_doc(text)
    tokens = doc.text.tokens
    for idx, content in (expected_tokens or {}).items():
        assert idx < len(tokens), f"token index {idx} out of range for {text!r}"
        assert tokens[idx].content == content, f"token {idx} is {tokens[idx].content!r}, expected {content!r}"
    HybridCorefPipeline().run(doc)
    return doc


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
    _assert_in_cluster_with(doc, "I", speaker)


def test_ac1_according_to_links_i_to_the_named_speaker():
    doc = _coref_doc('According to Boris Johnson, "I never lied."', {0: "According", 2: "Boris", 6: "I"})
    _assert_in_cluster_with(doc, 6, 2)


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
    _assert_unresolved(doc, "I")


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
    _assert_in_cluster_with(doc, "I", speaker)


def test_ac2_colon_label_links_i_to_the_label():
    doc = _coref_doc('Johnson: "I never lied"', {0: "Johnson", 1: ":", 3: "I"})
    _assert_in_cluster_with(doc, 3, 0)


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
    _assert_unresolved(doc, "I")


# --------------------------------------------------------------------------------------------------
# AC3: both parts of a split quote get the same speaker.
# --------------------------------------------------------------------------------------------------


def test_ac3_split_quote_i_links_to_the_interrupting_pronoun_speaker():
    # With no earlier noun phrase, "he" has no antecedent of its own, so "I" resolves to "he".
    text = '"I," he said, "think we should go."'
    doc = _coref_doc(text, {1: "I", 4: "he", 5: "said"})
    _assert_in_cluster_with(doc, 1, 4)
    _assert_in_cluster_with(doc, "I", "HE")


def test_ac3_split_quote_i_resolves_to_antecedent_of_he():
    text = 'Boris Johnson paused. "I," he said, "think we should go."'
    doc = _coref_doc(text, {0: "Boris", 5: "I", 8: "he", 9: "said"})
    _assert_in_cluster_with(doc, 8, 0)  # precondition: "he" resolves to Boris Johnson
    _assert_in_cluster_with(doc, "I", BORIS)


def test_ac3_split_quote_with_named_speaker():
    doc = _coref_doc('"I," Boris Johnson said, "think we should go."')
    _assert_in_cluster_with(doc, "I", BORIS)


# Guard (AC3): a first quote ending in sentence-final punctuation is not the first half of a split
# quote, so it does not take the speaker of the quote that follows the attribution.
def test_ac3_guard_sentence_final_first_quote_is_not_split():
    text = '"I am done." Boris Johnson said, "You should go home."'
    doc = _coref_doc(text, {1: "I", 4: ".", 5: '"', 6: "Boris"})
    _assert_unresolved(doc, "I")


# --------------------------------------------------------------------------------------------------
# AC4: an unattributed quote straight after an attributed quote, in the same paragraph, takes its speaker.
# --------------------------------------------------------------------------------------------------

FOLLOW_ON = '"I am tired," Johnson said. "My team needs a rest."'


def test_ac4_follow_on_quote_takes_previous_speaker():
    doc = _coref_doc(FOLLOW_ON)
    _assert_in_cluster_with(doc, "I", JOHNSON)
    _assert_in_cluster_with(doc, "My", JOHNSON)


# Story 137: both "I" and "My" join Johnson's cluster, so the old "not directly through the first quote's I" check has
# no cluster equivalent; the follow-on "My" must share the speaker's cluster.
def test_ac4_follow_on_quote_links_to_speaker_not_to_first_quote_i():
    doc = _coref_doc(FOLLOW_ON, {1: "I", 6: "Johnson", 10: "My"})
    _assert_in_cluster_with(doc, 10, 6)
    _assert_in_cluster_with(doc, 1, 6)


# Guard (AC4): after a paragraph break the unattributed quote gets no speaker.
def test_ac4_guard_paragraph_break_stops_inheritance():
    text = '"I am tired," Johnson said.\n\n"My team needs a rest."'
    doc = _coref_doc(text, {1: "I", 6: "Johnson", 9: "\n\n", 11: "My"})
    _assert_not_in_cluster_with(doc, 11, 6)
    _assert_not_in_cluster_with(doc, 11, 1)
    _assert_in_cluster_with(doc, "I", JOHNSON)
    _assert_unresolved(doc, "My")


# Guard (AC4): a paragraph break also stops speaker search when the parser attaches the next quote's
# verb to the earlier speech verb (spaCy parses "needs" as a ccomp of "said" here).
def test_ac4_guard_paragraph_break_stops_speaker_search_across_parse_attachment():
    text = 'Boris Johnson said: "I am tired."\n\n"My team needs a rest."'
    doc = _coref_doc(text, {0: "Boris", 2: "said", 5: "I", 10: "\n\n", 12: "My"})
    _assert_in_cluster_with(doc, 5, 0)
    _assert_not_in_cluster_with(doc, 12, 0)
    _assert_not_in_cluster_with(doc, 12, 5)
    _assert_in_cluster_with(doc, "I", BORIS)
    _assert_unresolved(doc, "My")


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
    _assert_in_cluster_with(doc, "I", JOHNSON)
    for plural in plurals:
        _assert_not_in_cluster_with(doc, plural, JOHNSON)


def test_ac4_guard_follow_on_plural_has_no_link_to_speaker():
    doc = _coref_doc('"I am tired," Johnson said. "We need a rest."', {6: "Johnson", 10: "We"})
    _assert_not_in_cluster_with(doc, 10, 6)


# --------------------------------------------------------------------------------------------------
# AC5: a quote running over several paragraphs counts as one quote with one speaker.
# --------------------------------------------------------------------------------------------------


def test_ac5_two_paragraph_quote_has_one_speaker():
    text = 'Boris Johnson said: "I am tired.\n\n"My team needs a rest."'
    doc = _coref_doc(text, {0: "Boris", 4: '"', 5: "I", 9: "\n\n", 10: '"', 11: "My", 17: '"'})
    _assert_in_cluster_with(doc, "I", BORIS)
    _assert_in_cluster_with(doc, "My", BORIS)


def test_ac5_three_paragraph_quote_has_one_speaker():
    text = 'Boris Johnson said: "I am tired.\n\n"My team needs a rest.\n\n"Give me a break."'
    doc = _coref_doc(text, {5: "I", 9: "\n\n", 10: '"', 11: "My", 17: "\n\n", 18: '"', 20: "me", 24: '"'})
    _assert_in_cluster_with(doc, "I", BORIS)
    _assert_in_cluster_with(doc, "My", BORIS)
    _assert_in_cluster_with(doc, "me", BORIS)


# --------------------------------------------------------------------------------------------------
# AC6: a speech verb joined to another verb by "and" takes that verb's subject as the speaker.
# --------------------------------------------------------------------------------------------------


def test_ac6_coordinated_speech_verb_takes_shared_subject():
    text = 'Boris Johnson stood up and said, "I will not resign."'
    doc = _coref_doc(text, {0: "Boris", 2: "stood", 4: "and", 5: "said", 8: "I"})
    _assert_in_cluster_with(doc, 8, 0)
    _assert_in_cluster_with(doc, "I", BORIS)


# Guard (AC6): a coordinated verb that is not a speech verb names no speaker.
def test_ac6_guard_coordinated_non_speech_verb_names_no_speaker():
    doc = _coref_doc('Boris Johnson stood up and laughed, "I will not resign."')
    _assert_unresolved(doc, "I")


# Guard (AC6): a coordinated speech verb with its own subject keeps that subject as the speaker.
def test_ac6_guard_coordinated_speech_verb_with_own_subject():
    text = 'Boris Johnson stood up and Keir Starmer said, "I will not resign."'
    doc = _coref_doc(text, {0: "Boris", 5: "Keir", 7: "said", 10: "I"})
    _assert_in_cluster_with(doc, 10, 5)
    _assert_not_in_cluster_with(doc, 10, 0)
    _assert_in_cluster_with(doc, "I", STARMER)


# --------------------------------------------------------------------------------------------------
# Review additions: regression tests and coverage gaps found in independent review.
# --------------------------------------------------------------------------------------------------


# AC1 wiring: attribution phrases come from the language object, not a hard-coded list.
def test_ac1_attribution_phrases_come_from_language_object(monkeypatch: pytest.MonkeyPatch):
    from lang3s.nlp.language import English

    monkeypatch.setattr(English, "attribution_phrases", property(lambda self: frozenset({"next to"})), raising=False)

    next_to = _coref_doc('Next to Boris Johnson, "I never lied."')
    _assert_in_cluster_with(next_to, "I", BORIS)

    according_to = _coref_doc('According to Boris Johnson, "I never lied."')
    _assert_unresolved(according_to, "I")


# AC1: a trailing "according to" phrase after the quote names the speaker.
def test_ac1_trailing_according_to_names_the_speaker():
    text = '"I never lied," according to Boris Johnson.'
    doc = _coref_doc(text, {1: "I", 6: "according", 8: "Boris"})
    _assert_in_cluster_with(doc, 1, 8)
    _assert_in_cluster_with(doc, "I", BORIS)


# AC1 precedence: a speech verb's subject beats a fronted "according to" phrase.
def test_ac1_speech_verb_subject_takes_precedence_over_according_to():
    text = 'According to Boris Johnson, Keir Starmer said, "I never lied."'
    doc = _coref_doc(text, {0: "According", 2: "Boris", 5: "Keir", 7: "said", 10: "I"})
    _assert_in_cluster_with(doc, 10, 5)
    _assert_not_in_cluster_with(doc, 10, 2)
    _assert_in_cluster_with(doc, "I", STARMER)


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
    doc = _coref_doc(text, expected_tokens)
    _assert_not_in_cluster_with(doc, pronoun, speaker)
    _assert_unresolved(doc, "I")


# AC3 guard: the second part of a split quote must belong to the same attribution, not a later clause.
def test_ac3_guard_split_quote_does_not_cross_into_another_speakers_clause():
    text = '"I am tired," Boris Johnson said, and Keir Starmer laughed, "I agree."'
    doc = _coref_doc(text, {1: "I", 6: "Boris", 8: "said", 11: "Keir", 13: "laughed", 16: "I"})
    _assert_in_cluster_with(doc, 1, 6)
    _assert_not_in_cluster_with(doc, 16, 6)
    _assert_not_in_cluster_with(doc, 16, 11)
    _assert_in_cluster_with(doc, 1, BORIS)
    _assert_unresolved(doc, 16)


def test_ac3_guard_first_quote_does_not_take_a_later_clauses_speaker():
    text = '"I am tired," Boris Johnson laughed, and Keir Starmer said, "I agree."'
    doc = _coref_doc(text, {1: "I", 6: "Boris", 8: "laughed", 11: "Keir", 13: "said", 16: "I"})
    _assert_in_cluster_with(doc, 16, 11)
    _assert_not_in_cluster_with(doc, 1, 11)
    _assert_not_in_cluster_with(doc, 1, 6)
    _assert_unresolved(doc, 1)
    _assert_in_cluster_with(doc, 16, STARMER)


def test_ac3_guard_reported_speech_between_quotes_is_not_a_split_quote():
    text = '"Yes," Boris Johnson said that the report was wrong, "I never lied."'
    doc = _coref_doc(text, {1: "Yes", 4: "Boris", 6: "said", 7: "that", 14: "I"})
    _assert_not_in_cluster_with(doc, 14, 4)
    _assert_unresolved(doc, "I")


# AC3: pronouns in the second part of a split quote resolve like the first part.
def test_ac3_split_quote_second_part_my_resolves_like_i():
    text = '"I," he said, "think my plan will work."'
    doc = _coref_doc(text, {1: "I", 4: "he", 9: "my"})
    _assert_in_cluster_with(doc, 9, 4)
    _assert_in_cluster_with(doc, "I", "HE")
    _assert_in_cluster_with(doc, "my", "HE")


def test_ac3_split_quote_second_part_my_resolves_to_antecedent_of_he():
    text = 'Boris Johnson paused. "I," he said, "think my plan will work."'
    doc = _coref_doc(text, {0: "Boris", 5: "I", 8: "he", 13: "my"})
    _assert_in_cluster_with(doc, 13, 0)
    _assert_in_cluster_with(doc, "my", BORIS)


def test_ac3_split_quote_singular_in_second_part_after_plural_first_part():
    text = '"We should go," Boris Johnson said, "because I am tired."'
    doc = _coref_doc(text, {1: "We", 6: "Boris", 8: "said", 12: "I"})
    _assert_in_cluster_with(doc, 12, 6)
    _assert_in_cluster_with(doc, "I", BORIS)


# AC4: a follow-on quote inherits the speaker even when the attributed quote ends in "?" or "!".
@pytest.mark.parametrize(
    ("text", "expected_tokens"),
    [
        ('"Will I win?" Boris Johnson asked. "My team needs a rest."', {2: "I", 4: "?", 6: "Boris", 11: "My"}),
        ('"I am sorry!" Boris Johnson shouted. "My team needs a rest."', {1: "I", 4: "!", 6: "Boris", 11: "My"}),
    ],
)
def test_ac4_follow_on_after_question_or_exclamation_takes_previous_speaker(text: str, expected_tokens: dict[int, str]):
    doc = _coref_doc(text, expected_tokens)
    _assert_in_cluster_with(doc, 11, 6)
    _assert_in_cluster_with(doc, "I", BORIS)
    _assert_in_cluster_with(doc, "My", BORIS)


# AC4 guard: a line break between the quotes means the second quote is not straight after the first,
# so it does not inherit the speaker.
def test_ac4_guard_single_newline_stops_inheritance():
    text = '"I am tired," Johnson said.\n"My team needs a rest."'
    doc = _coref_doc(text, {1: "I", 6: "Johnson", 9: "\n", 11: "My"})
    _assert_not_in_cluster_with(doc, 11, 6)
    _assert_in_cluster_with(doc, "I", JOHNSON)
    _assert_unresolved(doc, "My")


# AC4 guard: narration between the quotes means the second quote is not straight after the first.
def test_ac4_guard_intervening_narration_stops_inheritance():
    text = '"I am tired," Johnson said. He paused. "My team needs a rest."'
    doc = _coref_doc(text, {1: "I", 6: "Johnson", 9: "He", 13: "My"})
    _assert_not_in_cluster_with(doc, 13, 6)
    _assert_unresolved(doc, "My")


# AC2 guard: a colon label must be a name or a person title, not a generic word.
@pytest.mark.parametrize("label", ["Update", "Quote"])
def test_ac2_guard_non_person_colon_label_names_no_speaker(label: str):
    text = f'{label}: "I never lied."'
    doc = _coref_doc(text, {0: label, 1: ":", 3: "I"})
    _assert_not_in_cluster_with(doc, 3, 0)
    _assert_unresolved(doc, "I")


def test_ac2_person_title_colon_label_names_the_speaker():
    text = 'The prime minister: "I never lied."'
    doc = _coref_doc(text, {0: "The", 2: "minister", 3: ":", 5: "I"})
    _assert_in_cluster_with(doc, 5, 0)
    _assert_in_cluster_with(doc, "I", PRIME_MINISTER)


# AC5: a multi-paragraph quote with a trailing attribution has one speaker.
def test_ac5_multi_paragraph_quote_with_trailing_attribution():
    text = '"I am tired.\n\n"My team needs a rest," Boris Johnson said.'
    doc = _coref_doc(text, {1: "I", 5: "\n\n", 6: '"', 7: "My", 13: '"', 14: "Boris", 16: "said"})
    _assert_in_cluster_with(doc, 1, 14)
    _assert_in_cluster_with(doc, 7, 14)
    _assert_in_cluster_with(doc, "I", BORIS)
    _assert_in_cluster_with(doc, "My", BORIS)


# AC5: curly quotes work the same way for multi-paragraph quotes.
def test_ac5_multi_paragraph_quote_with_curly_quotes():
    text = "Boris Johnson said: “I am tired.\n\n“My team needs a rest.”"
    doc = _coref_doc(text, {0: "Boris", 4: "“", 5: "I", 9: "\n\n", 10: "“", 11: "My", 17: "”"})
    _assert_in_cluster_with(doc, "I", BORIS)
    _assert_in_cluster_with(doc, "My", BORIS)
