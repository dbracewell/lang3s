"""Person-name compatibility checks shared by the neural ranker's sieve and the deterministic sieve coref.

Two ``Person`` mentions such as ``John Smith`` and ``Mary Jones`` cannot corefer when their non-title name words do
not overlap. Titles and honorifics (``Mr.``, ``President``) are ignored, so ``Mr. Smith`` stays compatible with
``John Smith``. The module imports only the standard library so light callers can reuse it.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from typing import Any

__all__ = ["PERSON_HONORIFICS", "is_incompatible_person_pair", "person_name_words"]

PERSON_HONORIFICS = frozenset({"mr", "mrs", "ms", "miss", "dr", "prof", "rev", "fr", "sr", "jr", "sir", "madam"})


def person_name_words(text: str, common_person_titles: Collection[str]) -> set[str]:
    """Extract normalized non-title words from a person mention string."""
    words: set[str] = set()
    for token in text.split():
        cleaned = re.sub(r"\W+", "", token).lower()
        if cleaned and cleaned not in common_person_titles and cleaned not in PERSON_HONORIFICS:
            words.add(cleaned)
    return words


def is_incompatible_person_pair(
    m_ner: Any,
    m_pos: str,
    m_text: str,
    c_ner: Any,
    c_pos: str,
    c_text: str,
    common_person_titles: Collection[str],
) -> bool:
    """Return True if two non-pronoun Person mentions (``ner == 1``) have zero overlapping name words."""
    if m_ner != 1 or c_ner != 1:
        return False
    if m_pos == "PRON" or c_pos == "PRON":
        return False
    if m_text.strip().lower() in common_person_titles or c_text.strip().lower() in common_person_titles:
        return False
    m_words = person_name_words(m_text, common_person_titles)
    c_words = person_name_words(c_text, common_person_titles)
    if not m_words or not c_words:
        return False
    return len(m_words.intersection(c_words)) == 0
