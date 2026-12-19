"""Story 106: "I" in direct speech written without quote marks resolves to the speaker.

Covers fronted direct speech (the reported clause before the speech verb), indirect speech after the verb,
and transcript speaker labels (a name followed by a colon at the start of a line, applying to that line only).

Link assertions first check the surface form of every token index they use, so a tokenization shift
fails loudly instead of letting a link assertion pass vacuously.

Story 137: every scenario runs through ``HybridCorefPipeline.run`` and asserts cluster membership. A pronoun is
"linked" to a mention when both are members of one predicted cluster; a pronoun is "unresolved" when its cluster (if
any) holds no earlier mention and no non-pronoun mention.
"""

import pytest

from lang3s.nlp.pipeline.coref.eval.coref_eval import extract_predicted_clusters
from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import Document, Metadata, TextAnnotation

BORIS = "BORIS JOHNSON"
JOHNSON = "JOHNSON"
STARMER = "STARMER"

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


def _check_tokens(doc: Document, text: str, expected_tokens: dict[int, str]) -> None:
    tokens = doc.text.tokens
    for idx, content in expected_tokens.items():
        assert idx < len(tokens), f"token index {idx} out of range for {text!r}"
        assert tokens[idx].content == content, f"token {idx} is {tokens[idx].content!r}, expected {content!r}"


def _coref_doc(text: str, expected_tokens: dict[int, str] | None = None) -> Document:
    """Parse ``text``, check the surface form of every token index a test uses, and run the hybrid pipeline."""
    doc = _parsed_doc(text)
    _check_tokens(doc, text, expected_tokens or {})
    HybridCorefPipeline().run(doc)
    return doc


def _assert_no_clusters(doc: Document) -> None:
    """The pipeline linked nothing: no predicted cluster at all."""
    assert extract_predicted_clusters(doc) == [], f"unexpected clusters: {_describe(doc)}"


# --------------------------------------------------------------------------------------------------
# AC1: a reported clause before the speech verb is direct speech.
# --------------------------------------------------------------------------------------------------

FRONTED = "I'm not resigning, Boris Johnson told the BBC."


def test_ac1_fronted_direct_speech_i_resolves_to_speaker():
    doc = _coref_doc(FRONTED, {0: "I", 5: "Boris", 7: "told"})
    _assert_in_cluster_with(doc, 0, BORIS)


def test_ac1_fronted_direct_speech_links_i_to_speaker():
    doc = _coref_doc(FRONTED, {0: "I", 5: "Boris", 6: "Johnson", 7: "told"})
    _assert_in_cluster_with(doc, 0, 5)


NARRATOR_THEN_FRONTED = "I met him. I'm not resigning, Boris Johnson told the BBC."


# AC1 with story 104 isolation: the unquoted speech span behaves like a quote.
def test_ac1_fronted_speech_after_narrator_i_resolves_to_speaker():
    doc = _coref_doc(NARRATOR_THEN_FRONTED, {0: "I", 4: "I", 9: "Boris", 11: "told"})
    _assert_in_cluster_with(doc, 4, BORIS)
    _assert_unresolved(doc, 0)


def test_ac1_fronted_speech_i_is_isolated_from_narrator_i():
    doc = _coref_doc(NARRATOR_THEN_FRONTED, {0: "I", 4: "I", 9: "Boris", 11: "told"})
    _assert_in_cluster_with(doc, 4, 9)
    _assert_not_in_cluster_with(doc, 4, 0)
    _assert_not_in_cluster_with(doc, 0, 9)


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
    doc = _coref_doc(text, tokens)
    _assert_unresolved(doc, i_idx)
    _assert_not_in_cluster_with(doc, i_idx, 0)


# --------------------------------------------------------------------------------------------------
# AC3: a transcript speaker label at the start of a line names the speaker.
# --------------------------------------------------------------------------------------------------

LABEL = "JOHNSON: I think we should leave."


def test_ac3_transcript_label_names_the_speaker():
    doc = _coref_doc(LABEL, {0: "JOHNSON", 1: ":", 2: "I"})
    _assert_in_cluster_with(doc, 2, JOHNSON)


def test_ac3_transcript_label_links_i_to_the_label():
    doc = _coref_doc(LABEL, {0: "JOHNSON", 1: ":", 2: "I"})
    _assert_in_cluster_with(doc, 2, 0)


# Guard (AC3): a label that is not at the start of a line names no speaker.
def test_ac3_guard_label_not_at_line_start_names_no_speaker():
    doc = _coref_doc("Yesterday JOHNSON: I agree.", {0: "Yesterday", 1: "JOHNSON", 2: ":", 3: "I"})
    _assert_unresolved(doc, 3)


# --------------------------------------------------------------------------------------------------
# AC4: a transcript label applies only to its own line.
# --------------------------------------------------------------------------------------------------

TWO_LINES = "JOHNSON: I agree.\nSTARMER: I do not."
TWO_LINES_TOKENS = {0: "JOHNSON", 1: ":", 2: "I", 5: "\n", 6: "STARMER", 7: ":", 8: "I"}


def test_ac4_each_line_takes_its_own_label():
    doc = _coref_doc(TWO_LINES, TWO_LINES_TOKENS)
    _assert_in_cluster_with(doc, 2, JOHNSON)
    _assert_in_cluster_with(doc, 8, STARMER)


def test_ac4_second_line_i_links_to_its_label_not_to_first_i():
    doc = _coref_doc(TWO_LINES, TWO_LINES_TOKENS)
    _assert_in_cluster_with(doc, 2, 0)
    _assert_in_cluster_with(doc, 8, 6)
    _assert_not_in_cluster_with(doc, 8, 2)


THREE_LINES = "JOHNSON: I agree.\nSTARMER: I do not.\nJOHNSON: I insist."
THREE_LINES_TOKENS = {0: "JOHNSON", 2: "I", 6: "STARMER", 8: "I", 12: "\n", 13: "JOHNSON", 14: ":", 15: "I"}


def test_ac4_three_lines_each_take_their_own_label():
    doc = _coref_doc(THREE_LINES, THREE_LINES_TOKENS)
    _assert_in_cluster_with(doc, 2, JOHNSON)
    _assert_in_cluster_with(doc, 8, STARMER)
    _assert_in_cluster_with(doc, 15, JOHNSON)


def test_ac4_three_lines_third_i_not_linked_to_other_speaker():
    doc = _coref_doc(THREE_LINES, THREE_LINES_TOKENS)
    _assert_not_in_cluster_with(doc, 15, 8)
    _assert_not_in_cluster_with(doc, 15, 6)


NARRATION_BETWEEN = "JOHNSON: I agree.\nThe hearing paused.\nSTARMER: I do not."
NARRATION_BETWEEN_TOKENS = {0: "JOHNSON", 2: "I", 6: "The", 10: "\n", 11: "STARMER", 12: ":", 13: "I"}


def test_ac4_narration_line_between_labels():
    doc = _coref_doc(NARRATION_BETWEEN, NARRATION_BETWEEN_TOKENS)
    _assert_in_cluster_with(doc, 2, JOHNSON)
    _assert_in_cluster_with(doc, 13, STARMER)
    _assert_not_in_cluster_with(doc, 13, 2)


LABEL_THEN_NARRATOR = "JOHNSON: I agree.\nI left the room."
LABEL_THEN_NARRATOR_TOKENS = {0: "JOHNSON", 2: "I", 5: "\n", 6: "I", 7: "left"}


# Guard (AC4): the label does not carry onto the next, unlabelled line, and the narrator's "I" there
# is isolated from the labelled speech.
def test_ac4_label_does_not_carry_to_next_unlabelled_line():
    doc = _coref_doc(LABEL_THEN_NARRATOR, LABEL_THEN_NARRATOR_TOKENS)
    _assert_in_cluster_with(doc, 2, JOHNSON)
    _assert_unresolved(doc, 6)
    _assert_not_in_cluster_with(doc, 6, 0)
    _assert_not_in_cluster_with(doc, 6, 2)


# --------------------------------------------------------------------------------------------------
# AC5: a capitalised non-name word before a colon creates no speaker and no coreference (guards).
# --------------------------------------------------------------------------------------------------


def test_ac5_note_colon_creates_no_coreference():
    text = "Note: the vote is tomorrow."
    doc = _parsed_doc(text)
    _check_tokens(doc, text, {0: "Note", 1: ":"})
    entities_before = len(doc.text.entities)
    HybridCorefPipeline().run(doc)
    assert all(tok.get(Metadata.COREF_TEXT) is None for tok in doc.text.tokens)
    assert all(tok.get(Metadata.COREF) is None for tok in doc.text.tokens)
    assert len(doc.text.entities) == entities_before
    assert all(ent.get(Metadata.COREF) is None for ent in doc.text.entities)


def test_ac5_note_colon_before_first_person_names_no_speaker():
    text = "Note: I will be late."
    doc = _coref_doc(text, {0: "Note", 1: ":", 2: "I"})
    _assert_unresolved(doc, 2)
    _assert_no_clusters(doc)


# --------------------------------------------------------------------------------------------------
# Review regressions (story 106 independent review): AC1 fronted speech.
# --------------------------------------------------------------------------------------------------


# AC1/AC2: a fronted clause opened by a complementizer is indirect speech, so its "I" is the narrator's.
def test_review_fronted_that_clause_is_indirect_speech():
    text = "That I was wrong, Boris Johnson admitted."
    tokens = {0: "That", 1: "I", 4: ",", 5: "Boris", 7: "admitted"}
    doc = _coref_doc(text, tokens)
    _assert_unresolved(doc, 1)
    _assert_not_in_cluster_with(doc, 1, 5)


# AC1: fronted speech must end at the comma directly before its attribution, not across a paragraph break.
def test_review_fronted_speech_does_not_cross_paragraph_break():
    text = "I'm not resigning,\n\nBoris Johnson told the BBC."
    tokens = {0: "I", 4: ",", 5: "\n\n", 6: "Boris", 8: "told"}
    doc = _coref_doc(text, tokens)
    _assert_unresolved(doc, 0)
    _assert_not_in_cluster_with(doc, 0, 6)


# AC1: a quoted subject token is not a clean speaker mention; "I" is never attributed to the quote mark.
def test_review_fronted_speech_not_attributed_to_quoted_subject_token():
    text = 'I\'m not resigning, "Boris" told the BBC.'
    tokens = {0: "I", 4: ",", 5: '"', 6: "Boris", 7: '"', 8: "told"}
    doc = _coref_doc(text, tokens)
    cluster_id = _cluster_of(doc, 0)
    members = [] if cluster_id is None else [e.content for e in _members(doc, cluster_id)]
    assert not any('"' in content for content in members), members
    _assert_not_in_cluster_with(doc, 0, 5)


# AC1: an inverted attribution ("..., said Boris Johnson.") still names the speaker.
def test_review_fronted_speech_with_inverted_attribution():
    text = "I'm not resigning, said Boris Johnson."
    tokens = {0: "I", 4: ",", 5: "said", 6: "Boris", 7: "Johnson"}
    doc = _coref_doc(text, tokens)
    _assert_in_cluster_with(doc, 0, BORIS)
    _assert_in_cluster_with(doc, 0, 6)


# AC1 gap: the narrator's "I" in the sentence after fronted speech is neither the speaker nor the quoted "I".
def test_gap_narrator_i_after_fronted_speech_is_isolated():
    text = "I'm not resigning, Boris Johnson told the BBC. I doubt it."
    tokens = {0: "I", 5: "Boris", 7: "told", 11: "I", 12: "doubt"}
    doc = _coref_doc(text, tokens)
    _assert_in_cluster_with(doc, 0, BORIS)
    _assert_unresolved(doc, 11)
    _assert_not_in_cluster_with(doc, 11, 0)
    _assert_not_in_cluster_with(doc, 11, 5)


# AC1 gap: other first-person singular forms in fronted speech resolve to the speaker.
@pytest.mark.parametrize(
    ("text", "tokens", "pron_idx"),
    [
        ("Give me a break, Boris Johnson told the BBC.", {0: "Give", 1: "me", 4: ",", 5: "Boris", 7: "told"}, 1),
        ("My team is tired, Boris Johnson told the BBC.", {0: "My", 4: ",", 5: "Boris", 7: "told"}, 0),
    ],
)
def test_gap_fronted_speech_first_person_forms_resolve_to_speaker(text: str, tokens: dict[int, str], pron_idx: int):
    doc = _coref_doc(text, tokens)
    _assert_in_cluster_with(doc, pron_idx, BORIS)
    _assert_in_cluster_with(doc, pron_idx, 5)


# AC1 gap: first-person plural in fronted speech never resolves to the speaker, nor to a later narrator "We".
def test_gap_fronted_speech_plural_we_not_linked():
    text = "We will win, Boris Johnson told the BBC. We doubt it."
    tokens = {0: "We", 3: ",", 4: "Boris", 6: "told", 10: "We"}
    doc = _coref_doc(text, tokens)
    _assert_unresolved(doc, 0)
    _assert_unresolved(doc, 10)
    _assert_not_in_cluster_with(doc, 0, 4)
    _assert_not_in_cluster_with(doc, 10, 4)
    _assert_not_in_cluster_with(doc, 10, 0)


# AC1 gap: a pronoun speaker passes on its own antecedent to the fronted "I".
def test_gap_fronted_speech_pronoun_speaker():
    text = "Boris Johnson paused. I'm not resigning, he told the BBC."
    tokens = {0: "Boris", 4: "I", 8: ",", 9: "he", 10: "told"}
    doc = _coref_doc(text, tokens)
    _assert_in_cluster_with(doc, 4, BORIS)
    _assert_in_cluster_with(doc, 9, BORIS)


# AC2 gap: in indirect speech after a narrator sentence, "I" is the narrator, not the reporting subject.
def test_gap_indirect_speech_i_links_to_narrator_not_speaker():
    text = "I met him. Boris Johnson said I was wrong."
    tokens = {0: "I", 4: "Boris", 6: "said", 7: "I"}
    doc = _coref_doc(text, tokens)
    _assert_in_cluster_with(doc, 7, "I")
    _assert_in_cluster_with(doc, 7, 0)
    _assert_not_in_cluster_with(doc, 7, 4)


# --------------------------------------------------------------------------------------------------
# Review regressions and gaps: AC3-AC5 transcript labels.
# --------------------------------------------------------------------------------------------------


# AC3: a quoted word later in a labelled line does not cancel the label.
def test_review_label_line_with_inner_quoted_word():
    text = 'JOHNSON: I never used the word "resign".'
    tokens = {0: "JOHNSON", 1: ":", 2: "I", 7: '"', 8: "resign"}
    doc = _coref_doc(text, tokens)
    _assert_in_cluster_with(doc, 2, JOHNSON)
    _assert_in_cluster_with(doc, 2, 0)


# AC3 gap: the label covers the rest of its line, across spaCy sentence boundaries.
def test_gap_label_covers_later_sentence_on_same_line():
    text = "JOHNSON: I agree. My team is ready."
    tokens = {0: "JOHNSON", 1: ":", 2: "I", 5: "My"}
    doc = _coref_doc(text, tokens)
    _assert_in_cluster_with(doc, 2, JOHNSON)
    _assert_in_cluster_with(doc, 5, JOHNSON)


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
    doc = _coref_doc(text, tokens)
    _assert_in_cluster_with(doc, i_idx, speaker)
    _assert_in_cluster_with(doc, i_idx, 0)


# AC3 gap: plural "we" in labelled speech is not the speaker.
def test_gap_label_plural_we_not_speaker():
    text = LABEL
    tokens = {0: "JOHNSON", 2: "I", 4: "we"}
    doc = _coref_doc(text, tokens)
    _assert_unresolved(doc, 4)
    _assert_not_in_cluster_with(doc, 4, 0)


# AC4 gap: plural "We" on two labelled lines are not linked to each other or to either label.
def test_gap_label_lines_plural_we_no_cross_link():
    text = "JOHNSON: We agree.\nSTARMER: We do not."
    tokens = {0: "JOHNSON", 2: "We", 5: "\n", 6: "STARMER", 8: "We"}
    doc = _coref_doc(text, tokens)
    _assert_unresolved(doc, 2)
    _assert_unresolved(doc, 8)
    _assert_no_clusters(doc)


# AC5: a proper-noun place or date before a colon is not a speaker.
@pytest.mark.parametrize("label", ["London", "Monday"])
def test_review_place_or_date_label_names_no_speaker(label: str):
    text = f"{label}: I arrived today."
    tokens = {0: label, 1: ":", 2: "I", 3: "arrived"}
    doc = _coref_doc(text, tokens)
    _assert_unresolved(doc, 2)
    _assert_no_clusters(doc)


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
    doc = _coref_doc(text, tokens)
    assert all(tok.get(Metadata.COREF_TEXT) is None for tok in doc.text.tokens)
    _assert_no_clusters(doc)
