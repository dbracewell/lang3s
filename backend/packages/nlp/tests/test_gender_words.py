"""Story 123: ``MASCULINE_WORDS`` and ``FEMININE_WORDS`` hold gendered common nouns and titles, not given names.

Given names take their gender from the bundled ``GenderLexicon`` data. A list entry is a given name when it is a key
of the bundled ``given_names`` section and not a WordNet person noun in the bundled ``person_nouns.txt``. A small
allowlist of titles that also appear as given names (``mr``, ``lord``, ``count``, ``queen``) stays in the lists.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from lang3s.nlp.pipeline.coref import gender_words as _gender_words
from lang3s.nlp.pipeline.coref.gender_words import FEMININE_WORDS, MASCULINE_WORDS

_COREF_DIR = Path(_gender_words.__file__).resolve().parent
TITLE_ALLOWLIST = frozenset({"mr", "lord", "count", "queen"})


def _bundled_given_names() -> frozenset[str]:
    with gzip.open(_COREF_DIR / "gender_data.json.gz", "rt", encoding="utf-8") as fh:
        payload = json.load(fh)
    return frozenset(str(name).lower() for name in payload["given_names"])


def _bundled_person_nouns() -> frozenset[str]:
    return frozenset(
        stripped.lower()
        for line in (_COREF_DIR / "person_nouns.txt").read_text(encoding="utf-8").splitlines()
        if (stripped := line.strip()) and not stripped.startswith("#")
    )


GIVEN_NAMES = _bundled_given_names()
PERSON_NOUNS = _bundled_person_nouns()


def _given_name_entries(words: frozenset[str]) -> list[str]:
    return sorted(
        w
        for w in words
        if w.lower() in GIVEN_NAMES and w.lower() not in PERSON_NOUNS and w.lower() not in TITLE_ALLOWLIST
    )


def test_bundled_data_sanity():
    """The guard below is only meaningful if the bundled data actually loaded."""
    assert "jordan" in GIVEN_NAMES
    assert "king" in PERSON_NOUNS


# --------------------------------------------------------------------------------------------------------------------
# AC2: a unit test fails if either list contains a bundled given name that is not a person noun
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("list_name", "words"),
    [("MASCULINE_WORDS", MASCULINE_WORDS), ("FEMININE_WORDS", FEMININE_WORDS)],
)
def test_gender_word_list_has_no_given_names(list_name: str, words: frozenset[str]):
    offenders = _given_name_entries(words)
    assert not offenders, (
        f"{list_name} contains {len(offenders)} entries that are bundled given names and not person nouns: {offenders}"
    )


# --------------------------------------------------------------------------------------------------------------------
# AC1: given names are removed; gendered nouns and titles stay
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["jordan", "mary", "john", "alex", "jessie", "marion", "willie"])
def test_example_given_names_removed(name: str):
    assert name not in MASCULINE_WORDS
    assert name not in FEMININE_WORDS


@pytest.mark.parametrize("word", ["king", "mr", "lord", "count", "uncle"])
def test_masculine_nouns_and_titles_stay(word: str):
    assert word in MASCULINE_WORDS


@pytest.mark.parametrize("word", ["actress", "widow", "queen", "mother", "nun"])
def test_feminine_nouns_and_titles_stay(word: str):
    assert word in FEMININE_WORDS
