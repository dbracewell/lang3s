"""Story 103: quoted first-person pronouns resolve to the speaker named by a speech verb.

Story 137: every scenario runs through ``HybridCorefPipeline.run`` and asserts cluster membership. A pronoun
"resolves to" a mention when both are members of one predicted cluster; a pronoun is "unresolved" when its cluster (if
any) holds no earlier mention and no non-pronoun mention, i.e. nothing it could have taken as its antecedent.
"""

import pytest

from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import Document, Metadata, TextAnnotation

BORIS = "BORIS JOHNSON"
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


def _coref_doc(text: str) -> Document:
    doc = Document.create_text_document(
        document_id="doc1",
        document_title="Test Document",
        text_content=text,
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
    HybridCorefPipeline().run(doc)
    return doc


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


# AC1: quoted "I" resolves to the speaker in the four canonical attribution forms.
@pytest.mark.parametrize(
    ("text", "speaker"),
    [
        ('"I think we should leave," said Boris Johnson.', BORIS),
        ('"I think we should leave," Boris Johnson said.', BORIS),
        ('Boris Johnson said: "I think we should leave."', BORIS),
        ('"I won\'t resign," the prime minister told reporters.', PRIME_MINISTER),
    ],
)
def test_ac1_quoted_i_resolves_to_speaker(text: str, speaker: str):
    doc = _coref_doc(text)
    _assert_in_cluster_with(doc, "I", speaker)


# AC2: every first-person singular form inside an attributed quote resolves to the speaker.
@pytest.mark.parametrize(
    ("text", "pronoun"),
    [
        ('"Give it to me," said Boris Johnson.', "me"),
        ('"My team is tired," Boris Johnson said.', "My"),
        ('"The decision is mine," Boris Johnson said.', "mine"),
        ('"I blame myself," Boris Johnson said.', "myself"),
        ('"I blame myself," Boris Johnson said.', "I"),
    ],
)
def test_ac2_first_person_singular_forms_resolve_to_speaker(text: str, pronoun: str):
    doc = _coref_doc(text)
    _assert_in_cluster_with(doc, pronoun, BORIS)


# AC2: a quote that spaCy splits into several sentences is still one quote.
def test_ac2_multi_sentence_quote_counts_as_one_quote():
    doc = _coref_doc('Boris Johnson said, "I am tired. My team is tired."')
    assert len(doc.text.sentences) >= 2  # precondition: spaCy splits the quote
    _assert_in_cluster_with(doc, "I", BORIS)
    _assert_in_cluster_with(doc, "My", BORIS)


# AC3: a pronoun speaker passes on its own antecedent to the quoted "I".
def test_ac3_pronoun_speaker_resolves_quoted_i_to_antecedent():
    doc = _coref_doc('Boris Johnson arrived late. "I am sorry," he said.')
    _assert_in_cluster_with(doc, "he", BORIS)
    _assert_in_cluster_with(doc, "I", BORIS)


# AC4: first-person plural forms inside a quote never resolve to the speaker.
@pytest.mark.parametrize(
    ("text", "pronoun"),
    [
        ('"I think we should leave," said Boris Johnson.', "we"),
        ('"We will win and our team will help us," Boris Johnson said.', "We"),
        ('"We will win and our team will help us," Boris Johnson said.', "our"),
        ('"We will win and our team will help us," Boris Johnson said.', "us"),
        ('"Ours is the best and we did it ourselves," Boris Johnson said.', "Ours"),
        ('"Ours is the best and we did it ourselves," Boris Johnson said.', "we"),
        ('"Ours is the best and we did it ourselves," Boris Johnson said.', "ourselves"),
    ],
)
def test_ac4_first_person_plural_never_resolves_to_speaker(text: str, pronoun: str):
    doc = _coref_doc(text)
    _assert_not_in_cluster_with(doc, pronoun, BORIS)


# AC4: in the same quote, "I" goes to the speaker while "we" does not.
def test_ac4_singular_and_plural_in_same_quote():
    doc = _coref_doc('"I think we should leave," said Boris Johnson.')
    _assert_in_cluster_with(doc, "I", BORIS)
    _assert_not_in_cluster_with(doc, "we", BORIS)


# AC5: curly double quotes are recognised like straight ones.
@pytest.mark.parametrize(
    ("text", "speaker"),
    [
        ("“I think we should leave,” said Boris Johnson.", BORIS),
        ("Boris Johnson said: “I think we should leave.”", BORIS),
        ("“I won't resign,” the prime minister told reporters.", PRIME_MINISTER),
    ],
)
def test_ac5_curly_quotes_are_recognised(text: str, speaker: str):
    doc = _coref_doc(text)
    _assert_in_cluster_with(doc, "I", speaker)


# AC5: a quote with no closing mark gets no speaker; its "I" stays unresolved.
@pytest.mark.parametrize(
    "text",
    [
        'Boris Johnson said: "I think we should leave.',
        "Boris Johnson said: “I think we should leave.",
    ],
)
def test_ac5_unclosed_quote_gets_no_speaker(text: str):
    doc = _coref_doc(text)
    _assert_not_in_cluster_with(doc, "I", BORIS)
    _assert_unresolved(doc, "I")


# AC6: a non-speech verb does not attribute the quote.
def test_ac6_non_speech_verb_leaves_i_unresolved():
    doc = _coref_doc('"I agree," Boris Johnson laughed.')
    _assert_unresolved(doc, "I")


# AC6: the speech-verb set is read from the language object, not hard-coded.
def test_ac6_speech_verbs_come_from_language_object(monkeypatch: pytest.MonkeyPatch):
    from lang3s.nlp.language import English

    monkeypatch.setattr(English, "speech_verbs", property(lambda self: frozenset({"laugh"})), raising=False)

    laughed = _coref_doc('"I agree," Boris Johnson laughed.')
    _assert_in_cluster_with(laughed, "I", BORIS)

    said = _coref_doc('"I agree," Boris Johnson said.')
    _assert_unresolved(said, "I")


# Regression guard: a quote with no attributing speech verb leaves first-person pronouns unresolved.
def test_unattributed_quote_keeps_existing_behaviour():
    doc = _coref_doc('Boris Johnson arrived. "I am here."')
    _assert_unresolved(doc, "I")


# Review regression: a passive subject is the hearer or a dummy, never the speaker.
@pytest.mark.parametrize(
    ("text", "not_speaker"),
    [
        ('"I won\'t resign," reporters were told by Boris Johnson.', "REPORTERS"),
        ('"I will resign," it was reported.', "IT"),
        ('Boris Johnson was told: "I won\'t resign."', BORIS),
    ],
)
def test_passive_subject_is_not_the_speaker(text: str, not_speaker: str):
    doc = _coref_doc(text)
    _assert_not_in_cluster_with(doc, "I", not_speaker)


# Review regression: punctuation inside a quote must not attribute it to an earlier speech verb.
def test_punctuation_inside_quote_does_not_leak_earlier_speech_verb():
    doc = _coref_doc('Boris Johnson said "yes," and Keir Starmer laughed, "I agree."')
    _assert_unresolved(doc, "I")


# Review regression: tokens that only look like first-person pronouns are not linked to the speaker.
def test_noun_mine_is_not_linked():
    doc = _coref_doc('"The coal mine collapsed," Boris Johnson said.')
    _assert_unresolved(doc, "mine")


def test_verb_mine_is_not_linked():
    doc = _coref_doc('"We need to mine more lithium," Boris Johnson said.')
    _assert_unresolved(doc, "mine")


def test_roman_numeral_i_is_not_linked():
    doc = _coref_doc('"World War I ended," Boris Johnson said.')
    _assert_not_in_cluster_with(doc, "I", BORIS)


# Review regression: a quote mark only closes a quote of its own kind.
def test_straight_quote_does_not_close_unclosed_curly_quote():
    doc = _coref_doc('Boris Johnson said: “I think we should leave. "I agree," Keir Starmer said.')
    indices = _indices(doc, "I")
    assert len(indices) == 2
    _assert_not_in_cluster_with(doc, indices[0], BORIS)


def test_nested_curly_quote_inside_straight_quote():
    doc = _coref_doc('"He called it “great” and thanked me," Boris Johnson said.')
    _assert_in_cluster_with(doc, "me", BORIS)


# Review regression: a quote ending in ? or ! that spaCy splits from its attribution is still attributed.
@pytest.mark.parametrize(
    "text",
    [
        '"Will I win?" Boris Johnson asked.',
        '"I am sorry!" Boris Johnson shouted.',
    ],
)
def test_question_or_exclamation_quote_split_from_attribution(text: str):
    doc = _coref_doc(text)
    assert len(doc.text.sentences) == 2  # precondition: spaCy splits the quote from its attribution
    _assert_in_cluster_with(doc, "I", BORIS)


# Guard: a following speech verb that has its own clausal complement does not attribute the preceding quote.
def test_following_speech_verb_with_own_complement_does_not_attribute_quote():
    doc = _coref_doc('"Am I late?" Boris Johnson said that the train was slow.')
    _assert_unresolved(doc, "I")


# Review regression: the quoted-speech link overrides normal resolution only inside the quote.
def test_override_only_affects_quoted_first_person():
    doc = _coref_doc('I arrived. "I agree," Boris Johnson said.')
    indices = _indices(doc, "I")
    assert len(indices) == 2
    _assert_not_in_cluster_with(doc, indices[0], BORIS)
    _assert_in_cluster_with(doc, indices[1], BORIS)


# Story 106 review regression (restores a story-103 guard): an interjection subject such as "yes" is not
# a speaker, so the quoted "I" stays unresolved.
def test_interjection_subject_is_not_the_speaker():
    doc = _coref_doc('"I will win," yes said.')
    tokens = doc.text.tokens
    assert [tokens[idx].content for idx in (1, 6, 7)] == ["I", "yes", "said"]
    _assert_unresolved(doc, "I")
