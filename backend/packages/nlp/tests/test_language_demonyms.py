"""Story 111 AC5: ``Language.demonyms`` maps a lower-case demonym to the lower-case places it names.

English populates the mapping in ``language/en.py``. ``DefaultLanugage`` (any unspecialized language code) returns an
empty mapping.
"""

from collections.abc import Mapping

import pytest

from lang3s.nlp.language import DefaultLanugage, English, Language, get_language

STORY_DEMONYMS = [
    ("american", "united states"),
    ("british", "united kingdom"),
    ("french", "france"),
    ("japanese", "japan"),
]


def test_language_base_declares_an_abstract_demonyms_property():
    assert isinstance(getattr(Language, "demonyms", None), property)
    assert "demonyms" in Language.__abstractmethods__


def test_english_demonyms_is_a_mapping():
    assert isinstance(get_language("en").demonyms, Mapping)


@pytest.mark.parametrize(("demonym", "place"), STORY_DEMONYMS)
def test_english_demonyms_link_the_story_examples(demonym: str, place: str):
    assert place in get_language("en").demonyms[demonym]


def test_english_demonym_keys_and_places_are_lower_case():
    demonyms = English().demonyms
    assert demonyms
    for demonym, places in demonyms.items():
        assert demonym == demonym.lower()
        assert places, f"{demonym!r} names no place"
        assert all(place == place.lower() for place in places)


def test_english_demonyms_do_not_cross_link_countries():
    demonyms = get_language("en").demonyms
    assert "france" not in demonyms["american"]
    assert "united states" not in demonyms["french"]
    assert "japan" not in demonyms["british"]


# Pairs of places that are distinct entities: a single demonym naming both would let the demonym sieve chain them into
# one cluster. Spelling variants of one place (``united states`` / ``usa`` / ``america``) are fine and are not listed.
DISTINCT_PLACES = [
    frozenset({"north korea", "south korea"}),
    frozenset({"europe", "european union"}),
]


@pytest.mark.parametrize("pair", DISTINCT_PLACES, ids=lambda pair: " / ".join(sorted(pair)))
def test_english_demonyms_never_name_two_distinct_places(pair: frozenset[str]):
    demonyms = English().demonyms
    bridging = sorted(demonym for demonym, places in demonyms.items() if pair <= set(places))
    assert not bridging, f"demonyms {bridging} name both of the distinct places {sorted(pair)}"


def test_english_demonyms_keep_spelling_variants_of_one_place():
    american = get_language("en").demonyms["american"]
    assert {"united states", "usa"} <= set(american)


def test_default_language_demonyms_is_empty():
    assert len(DefaultLanugage("fr").demonyms) == 0


def test_unregistered_language_lookup_has_no_demonyms():
    demonyms = get_language("xx").demonyms
    assert isinstance(demonyms, Mapping)
    assert len(demonyms) == 0
