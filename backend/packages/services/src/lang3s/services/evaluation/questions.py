"""Turning a question into what a user would type into a search field."""

import re
import unicodedata

_EN_BE = "(?:is|are|was|were|am)"
_EN = re.compile(
    rf"\b(?:how (?:many|much|long|old|far|often)|what|which|who|whom|whose|when|where|why|how)\b(?: {_EN_BE}\b)?"
    rf"|^{_EN_BE}\b"
    r"|\b(?:do|does|did)\b"
)
_ES = re.compile(
    r"(?:\b(?:a|ante|bajo|con|contra|de|desde|durante|en|entre|hacia|hasta|para|por|según|sin|sobre|tras) )?"
    r"\b(?:qué|quién(?:es)?|cuál(?:es)?|cuándo|a?dónde|cómo|cuánt[oa]s?)\b"
    r"(?: (?:es|son|fue|era|fueron)\b)?"
)
_JA_WORD = "(?:いつ|どこ|誰|(?<!幾)何)"  # 幾何 is geometry
_JA = re.compile(rf"の?は{_JA_WORD}(?:(?:です|でした)か)?$|(?:です|でした)か$|{_JA_WORD}")

# The pattern of the question words, and what takes their place.
_QUESTION_WORDS = {"en": (_EN, " "), "es": (_ES, " "), "ja": (_JA, "")}


def short_question(text: str, language: str) -> str:
    """Return ``text`` in lower case, without punctuation and question words.

    If nothing would be left, the question words stay.
    """
    text = unicodedata.normalize("NFC", text).lower()
    if language == "en":
        text = re.sub(r"['’]s\b", "", text)
    text = "".join(" " if unicodedata.category(char).startswith("P") else char for char in text)
    text = _collapse(text)
    pattern, replacement = _QUESTION_WORDS[language]
    return _collapse(pattern.sub(replacement, text)) or text


def _collapse(text: str) -> str:
    return " ".join(text.split())
