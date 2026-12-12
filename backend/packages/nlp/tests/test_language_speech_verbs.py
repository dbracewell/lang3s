"""Story 103 AC6: speech verbs come from a ``speech_verbs`` property on the language object."""

import pytest

from lang3s.nlp.language import DefaultLanugage, English, Language, get_language

REQUIRED_ENGLISH_SPEECH_VERBS = {
    "say",
    "tell",
    "add",
    "reply",
    "ask",
    "claim",
    "insist",
    "warn",
    "explain",
    "write",
    "tweet",
}


def test_language_base_declares_speech_verbs():
    assert isinstance(getattr(Language, "speech_verbs", None), property)


@pytest.mark.parametrize("verb", sorted(REQUIRED_ENGLISH_SPEECH_VERBS))
def test_english_speech_verbs_include_required_lemma(verb: str):
    assert verb in get_language("en").speech_verbs


def test_english_speech_verbs_are_lemmas_not_inflections():
    verbs = English().speech_verbs
    assert REQUIRED_ENGLISH_SPEECH_VERBS <= set(verbs)
    assert "said" not in verbs
    assert "told" not in verbs


def test_english_speech_verbs_exclude_non_speech_verbs():
    verbs = get_language("en").speech_verbs
    assert "laugh" not in verbs
    assert "arrive" not in verbs


def test_default_language_speech_verbs_is_empty():
    verbs = DefaultLanugage("fr").speech_verbs
    assert len(verbs) == 0


def test_unregistered_language_lookup_has_no_speech_verbs():
    assert len(get_language("xx").speech_verbs) == 0


# --------------------------------------------------------------------------------------------------
# Story 105 AC1: attribution phrases ("according to") come from an ``attribution_phrases`` property.
# --------------------------------------------------------------------------------------------------


def test_language_base_declares_attribution_phrases():
    assert isinstance(getattr(Language, "attribution_phrases", None), property)


def test_english_attribution_phrases_include_according_to():
    assert "according to" in get_language("en").attribution_phrases


def test_english_attribution_phrases_exclude_plain_prepositions():
    phrases = English().attribution_phrases
    assert "next to" not in phrases
    assert "unlike" not in phrases


def test_default_language_attribution_phrases_is_empty():
    assert len(DefaultLanugage("fr").attribution_phrases) == 0


def test_unregistered_language_lookup_has_no_attribution_phrases():
    assert len(get_language("xx").attribution_phrases) == 0
