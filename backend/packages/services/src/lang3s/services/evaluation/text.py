"""Splitting passages into sentences without a language model."""

import re

# After a Latin sentence end followed by whitespace, or after a Japanese one that no other end or bracket follows.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|(?<=[。！？])(?![。！？」』）】〕〉》”’)\]])")


def split_sentences(text: str) -> list[str]:
    """Split ``text`` at line breaks and sentence ends. No sentence is empty."""
    parts = (part.strip() for line in text.splitlines() for part in _SENTENCE_END.split(line))
    return [part for part in parts if part]
