"""Count container for statistical gender, number, and animacy data used by coreference resolution.

Every entry maps a key to four counts in ``COUNT_ORDER``: ``[male, female, neutral, plural]``. Entries live in three
sections: normalized full phrases, lemmatized head nouns, and given names.
"""

from typing import Any

COUNT_ORDER: tuple[str, ...] = ("male", "female", "neutral", "plural")
SCHEMA_VERSION = 1

PHRASES = "phrases"
HEADS = "heads"
GIVEN_NAMES = "given_names"
SECTIONS: tuple[str, ...] = (PHRASES, HEADS, GIVEN_NAMES)

MALE, FEMALE, NEUTRAL, PLURAL = range(len(COUNT_ORDER))

# Lowercased pronoun -> count slot.
PRONOUN_SLOTS: dict[str, int] = {
    **dict.fromkeys(["he", "him", "his", "himself"], MALE),
    **dict.fromkeys(["she", "her", "hers", "herself"], FEMALE),
    **dict.fromkeys(["it", "its", "itself"], NEUTRAL),
    **dict.fromkeys(["they", "them", "their", "theirs", "themselves"], PLURAL),
}

Counts = dict[str, list[int]]


class GenderData:
    """Per-section ``key -> [male, female, neutral, plural]`` counts."""

    def __init__(self) -> None:
        self.phrases: Counts = {}
        self.heads: Counts = {}
        self.given_names: Counts = {}

    def section(self, name: str) -> Counts:
        if name not in SECTIONS:
            raise ValueError(f"unknown section {name!r}; expected one of {', '.join(SECTIONS)}")
        return getattr(self, name)

    def add(self, section: str, key: str, slot: int, count: int = 1) -> None:
        """Add ``count`` to ``key``'s ``slot`` in ``section``."""
        if count < 0:
            raise ValueError(f"count must not be negative, got {count}")
        if not 0 <= slot < len(COUNT_ORDER):
            raise ValueError(f"slot must be between 0 and {len(COUNT_ORDER) - 1}, got {slot}")
        counts = self.section(section).setdefault(key, [0] * len(COUNT_ORDER))
        counts[slot] += count

    def update(self, other: "GenderData") -> None:
        """Add ``other``'s counts to ``self`` in place; ``other`` is left unchanged and shares no lists."""
        for name in SECTIONS:
            target = self.section(name)
            for key, counts in other.section(name).items():
                total = target.get(key)
                if total is None:
                    target[key] = list(counts)
                else:
                    for slot, count in enumerate(counts):
                        total[slot] += count

    def merge(self, other: "GenderData") -> "GenderData":
        """Return a new object whose counts are the element-wise sums of ``self`` and ``other``."""
        merged = GenderData()
        merged.update(self)
        merged.update(other)
        return merged

    def filter_min_count(self, n: int) -> "GenderData":
        """Return a new object without entries whose total count is below ``n``."""
        filtered = GenderData()
        for name in SECTIONS:
            target = filtered.section(name)
            for key, counts in self.section(name).items():
                if sum(counts) >= n:
                    target[key] = list(counts)
        return filtered

    def to_json_dict(self, min_count: int) -> dict[str, Any]:
        """Serialize with schema metadata and every section's keys sorted."""
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "count_order": list(COUNT_ORDER),
            "min_count": min_count,
        }
        for name in SECTIONS:
            section = self.section(name)
            payload[name] = {key: list(section[key]) for key in sorted(section)}
        return payload
