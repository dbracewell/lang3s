"""Runtime gender, number, and animacy lookups backed by trained gender data.

The data holds ``[male, female, neutral, plural]`` counts in three sections: ``given_names`` (first names),
``heads`` (common-noun heads), and ``phrases`` (modifier + head). A bundled ``gender_data.json.gz`` ships next to
this module; ``config.models_dir / "gender_data.json.gz"`` (or ``gender_data.json``) overlays it per key. Both are
read lazily on the first lookup, so importing or constructing a lexicon reads nothing from disk.

Proper names use only ``given_names``. Common nouns use ``heads`` and ``phrases`` gender only when the head is a
person noun, because the possessive pattern skews inanimate heads (``injury``, ``career``) toward male. Heads in
the bundled ``group_nouns.txt`` (groups of people such as ``band`` or ``team``) are collective, animate, and Neut.
"""

from __future__ import annotations

import functools
import gzip
import json
import math
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lang3s.core import config, get_logger

from ._gender_words import FEMININE_WORDS, MASCULINE_WORDS

logger = get_logger(__name__)

_HERE = Path(__file__).resolve().parent
_BUNDLED_DATA = _HERE / "gender_data.json.gz"
_BUNDLED_PERSON_NOUNS = _HERE / "person_nouns.txt"
_BUNDLED_GROUP_NOUNS = _HERE / "group_nouns.txt"
_OVERRIDE_GZ = "gender_data.json.gz"
_OVERRIDE_JSON = "gender_data.json"
_SECTIONS = ("given_names", "heads", "phrases")

_MASC = "Masc"
_FEM = "Fem"
_NEUT = "Neut"
_AMBIGUOUS = frozenset({_MASC, _FEM})
_NEUTER = frozenset({_NEUT})

HONORIFICS = frozenset(
    {"mr", "mrs", "ms", "miss", "mx", "dr", "prof", "sir", "lady", "lord", "madam", "madame", "dame", "rev"}
)


@dataclass(frozen=True, slots=True)
class GenderInfo:
    """Gender (subset of ``{"Masc", "Fem", "Neut"}``), number (``"Sing"`` or ``"Plur"``), and animacy.

    ``collective`` is ``True`` for nouns naming a group of people (``band``, ``team``), which can be referred to
    as either ``it`` or ``they``.
    """

    gender: frozenset[str]
    number: str
    animate: bool
    collective: bool = False


Sections = dict[str, dict[str, Any]]


def _read_payload(path: Path) -> Any:
    if path.name.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def _sections(payload: Any) -> Sections:
    """Extract the count sections, raising ``ValueError`` when the payload has the wrong shape."""
    if not isinstance(payload, Mapping):
        raise ValueError("gender data payload is not an object")
    sections: Sections = {}
    for name in _SECTIONS:
        section = payload.get(name, {})  # pyright: ignore[reportUnknownMemberType]
        if not isinstance(section, Mapping):
            raise ValueError(f"gender data section {name!r} is not an object")
        # Keys are lowercased so mixed-case data is found and mixed-case override keys replace bundled ones.
        sections[name] = {str(k).lower(): v for k, v in section.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return sections


def _load_override() -> Sections | None:
    models_dir = config.models_dir
    path = models_dir / _OVERRIDE_GZ
    if not path.exists():
        path = models_dir / _OVERRIDE_JSON
        if not path.exists():
            return None
    try:
        return _sections(_read_payload(path))
    except (OSError, EOFError, json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        # gzip.BadGzipFile is an OSError and json.JSONDecodeError is a ValueError; both listed for clarity.
        logger.warning("Ignoring unreadable gender data override %s: %s", path, type(exc).__name__)
        return None


def _load_default_data() -> Sections:
    sections = _sections(_read_payload(_BUNDLED_DATA))
    override = _load_override()
    if override is not None:
        for name, entries in override.items():
            sections[name].update(entries)
    return sections


# Genuine person nouns missing from first-sense person_nouns.txt that were previously
# covered only by the hardcoded given-name lists (story 123).
_EXTRA_PERSON_NOUNS = frozenset({"mason"})


def _read_word_list(path: Path) -> set[str]:
    """Read a bundled word list, skipping blank lines and ``#`` comments."""
    return {
        stripped.lower()
        for line in path.read_text(encoding="utf-8").splitlines()
        if (stripped := line.strip()) and not stripped.startswith("#")
    }


def _load_default_person_nouns() -> frozenset[str]:
    words = _read_word_list(_BUNDLED_PERSON_NOUNS)
    return frozenset(
        words | {w.lower() for w in MASCULINE_WORDS} | {w.lower() for w in FEMININE_WORDS} | _EXTRA_PERSON_NOUNS
    )


def _load_default_group_nouns() -> frozenset[str]:
    return frozenset(_read_word_list(_BUNDLED_GROUP_NOUNS))


def _valid_count(c: Any) -> bool:
    """A count is a finite, non-negative int or float; bools, NaN, infinities, and negatives are malformed."""
    return isinstance(c, int | float) and not isinstance(c, bool) and math.isfinite(c) and c >= 0


def _counts(value: Any) -> tuple[int, int, int, int] | None:
    if not isinstance(value, list | tuple) or len(value) != 4:  # pyright: ignore[reportUnknownArgumentType]
        return None
    if not all(_valid_count(c) for c in value):  # pyright: ignore[reportUnknownVariableType]
        return None
    m, f, n, p = (int(c) for c in value)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return m, f, n, p


class GenderLexicon:
    """Answers gender, number, and animacy lookups for proper names and common nouns.

    Args:
        data: An explicit payload with ``given_names``, ``heads``, and ``phrases`` sections. When given, nothing is
            read from disk. When ``None``, the bundled data plus any ``config.models_dir`` override is loaded on the
            first lookup.
        person_nouns: Heads whose ``heads``/``phrases`` gender is trusted. Defaults to the bundled WordNet-derived
            list plus the Hobbs masculine and feminine words.
        group_nouns: Heads naming groups of people, answered as collective, animate, and Neut whatever their
            ``heads`` counts. Person nouns take precedence. Defaults to the bundled WordNet-derived list.
        min_count: Entries whose total count is below this are unknown.
        ratio: A gender is kept when its count times ``ratio`` reaches the largest gender count.
    """

    def __init__(
        self,
        data: Mapping[str, Any] | None = None,
        *,
        person_nouns: Iterable[str] | None = None,
        group_nouns: Iterable[str] | None = None,
        min_count: int = 5,
        ratio: float = 4.0,
    ) -> None:
        self._explicit_data = data
        self._explicit_person_nouns = None if person_nouns is None else frozenset(w.lower() for w in person_nouns)
        self._explicit_group_nouns = None if group_nouns is None else frozenset(w.lower() for w in group_nouns)
        self.min_count = min_count
        self.ratio = ratio
        self._data: Sections | None = None
        self._person_nouns: frozenset[str] | None = None
        self._group_nouns: frozenset[str] | None = None
        self._lock = threading.Lock()

    def _ensure_loaded(self) -> tuple[Sections, frozenset[str], frozenset[str]]:
        """Return the count sections, person nouns, and group nouns, loading any that are missing."""
        data, person_nouns, group_nouns = self._data, self._person_nouns, self._group_nouns
        if data is not None and person_nouns is not None and group_nouns is not None:
            return data, person_nouns, group_nouns
        with self._lock:
            if self._data is None:
                self._data = _load_default_data() if self._explicit_data is None else _sections(self._explicit_data)
            if self._person_nouns is None:
                self._person_nouns = (
                    _load_default_person_nouns()
                    if self._explicit_person_nouns is None
                    else self._explicit_person_nouns
                )
            if self._group_nouns is None:
                self._group_nouns = (
                    _load_default_group_nouns() if self._explicit_group_nouns is None else self._explicit_group_nouns
                )
            return self._data, self._person_nouns, self._group_nouns

    def _usable(self, value: Any) -> tuple[int, int, int, int] | None:
        counts = _counts(value)
        if counts is None or sum(counts) < self.min_count:
            return None
        return counts

    def _gender(self, counts: tuple[int, int, int, int]) -> frozenset[str]:
        m, f, n, _ = counts
        top = max(m, f, n)
        if top == 0:
            return _AMBIGUOUS
        return frozenset(
            label for label, count in ((_MASC, m), (_FEM, f), (_NEUT, n)) if count > 0 and count * self.ratio >= top
        )

    @staticmethod
    def _number(counts: tuple[int, int, int, int]) -> str:
        m, f, n, p = counts
        return "Plur" if p > max(m, f, n) else "Sing"

    def lookup_name(self, text: str) -> GenderInfo | None:
        """Look up a proper name by its first non-honorific token in ``given_names`` only."""
        tokens = [token.rstrip(".") for token in text.lower().split()]
        first = next((token for token in tokens if token and token not in HONORIFICS), None)
        if first is None:
            return None
        data, _, _ = self._ensure_loaded()
        counts = self._usable(data["given_names"].get(first))
        if counts is None:
            return None
        return GenderInfo(gender=self._gender(counts), number="Sing", animate=True)

    def lookup_noun(self, head: str, phrase: str | None = None) -> GenderInfo | None:
        """Look up a common noun; only person-noun heads take gender from ``phrases``/``heads``, others are Neut.

        Group nouns that are not person nouns are collective, animate, and Neut whatever their counts.
        """
        head = head.strip().lower()
        data, person_nouns, group_nouns = self._ensure_loaded()
        if head in person_nouns:
            counts = None
            if phrase is not None:
                counts = self._usable(data["phrases"].get(phrase.strip().lower()))
            if counts is None:
                counts = self._usable(data["heads"].get(head))
            if counts is None:
                return None
            gender = self._gender(counts)
            return GenderInfo(gender=gender, number=self._number(counts), animate=gender != _NEUTER)
        if head in group_nouns:
            return GenderInfo(gender=_NEUTER, number="Sing", animate=True, collective=True)
        counts = self._usable(data["heads"].get(head))
        if counts is None:
            return None
        return GenderInfo(gender=_NEUTER, number=self._number(counts), animate=False)


@functools.cache
def get_gender_lexicon() -> GenderLexicon:
    """Return the shared lexicon backed by the bundled data and any ``config.models_dir`` override."""
    return GenderLexicon()
