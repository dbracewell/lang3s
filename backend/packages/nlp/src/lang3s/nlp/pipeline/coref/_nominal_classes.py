"""Nominal semantic classes: common-noun lemmas mapped to the coreference ranker's NER classes.

The bundled ``nominal_classes.txt`` (next to ``group_nouns.txt``) lists ``lemma<TAB>class`` lines derived offline from
WordNet 3.0 by the first noun sense's hypernym closure (its header records the anchor synsets and the regeneration
command). WordNet is never used at runtime: ``load_nominal_classes`` only reads the text file, and ``nominal_class``
looks a lemma up in it so ``create_coref_mention`` can type a non-entity mention such as ``"the company"``.
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import cache
from pathlib import Path

__all__ = ["NOMINAL_CLASSES", "load_nominal_classes", "nominal_class", "parse_nominal_classes"]

NOMINAL_CLASSES = ("person", "organization", "geo_political_entity", "location", "facility", "product")
"""The classes a lemma can map to, in ``NER_MAP`` order."""

_BUNDLED = Path(__file__).resolve().parent / "nominal_classes.txt"


def parse_nominal_classes(lines: Iterable[str]) -> dict[str, str]:
    """Parse ``lemma<TAB>class`` lines into a lowercase lemma to class mapping.

    Blank lines and ``#`` header lines are skipped. Each other line must split on its single tab into a lemma and a
    class; whitespace around either field is ignored.

    Raises:
        ValueError: If a line does not have exactly one tab, its lemma or class is empty after stripping whitespace, or
            it names a class outside ``NOMINAL_CLASSES``.
    """
    classes: dict[str, str] = {}
    for number, raw in enumerate(lines, start=1):
        line = raw.rstrip("\r\n")
        if not line.strip() or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) != 2 or not fields[0].strip() or not fields[1]:
            raise ValueError(f"Line {number} is not a non-empty lemma and class separated by one tab: {line!r}")
        lemma, cls = fields[0].strip().lower(), fields[1].strip()
        if cls not in NOMINAL_CLASSES:
            raise ValueError(f"Line {number} has an unknown nominal class: {cls!r}")
        classes[lemma] = cls
    return classes


@cache
def _load_bundled() -> dict[str, str]:
    with _BUNDLED.open(encoding="utf-8") as handle:
        return parse_nominal_classes(handle)


def load_nominal_classes(path: Path | None = None) -> dict[str, str]:
    """Parse ``path``, or the bundled ``nominal_classes.txt`` when ``path`` is ``None`` (read once and cached)."""
    if path is None:
        return _load_bundled()
    with Path(path).open(encoding="utf-8") as handle:
        return parse_nominal_classes(handle)


def nominal_class(lemma: str) -> str | None:
    """The nominal class of the lowercased ``lemma``, or ``None`` when it is not listed."""
    return load_nominal_classes().get(lemma.lower())
