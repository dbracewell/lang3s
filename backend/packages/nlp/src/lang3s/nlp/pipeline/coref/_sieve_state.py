"""Entity-centric cluster store for the Stanford-style multi-pass sieve coreference resolver.

``CorefState`` is a Union-Find over ``SieveMention`` positions. Each root owns a ``MentionCluster`` that accumulates
its mentions' agreement attributes. An empty attribute set means "unknown" and acts as a wildcard; otherwise a merge
narrows the attribute to the intersection. A collective organization merged with ``they``-family pronouns keeps its
own number (the plural pronouns are licensed by the collective exception), so the cluster still blocks any other
plural regardless of merge order. ``can_merge`` blocks hard clashes so every sieve pass enforces cluster-level
agreement: ``Masc``/``Fem`` (any disjoint genders), ``Sing``/``Plur`` (unless a collective organization meets
``they``), ``animate``/``inanimate``, distinct ``PERSON`` names, and i-within-i (nested spans in one sentence whose
heads differ or are unknown; ``Prime Minister Boris Johnson`` may merge with ``Boris Johnson``, which shares its head).
A cluster holding a gendered pronoun (``he``, ``she``, ``him``, ``her``, ``his``, ``hers``; matched on the lowercased
text, so it holds even when the pronoun carries no animacy) never merges with a cluster that has at least one
non-pronoun mention and whose non-pronoun mentions are all ``inanimate`` (``the tour``); a pronoun-only cluster does
not count as inanimate.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from lang3s.nlp.language import get_language

from ._person_names import is_incompatible_person_pair
from ._sieve_mentions import SieveMention

__all__ = ["CorefState", "MentionCluster"]

# Plural third-person pronouns that may refer to a (grammatically singular) collective organization
PLURAL_THEY_PRONOUNS = frozenset({"they", "them", "their", "theirs", "themselves", "themself"})
# Gendered third-person pronouns that only refer to animate entities
GENDERED_PRONOUNS = frozenset({"he", "she", "him", "her", "his", "hers"})
# NER labels that name a person
PERSON_NER_TYPES = frozenset({"person", "per"})


def _narrow(a: frozenset[str], b: frozenset[str]) -> frozenset[str]:
    """Combine two compatible attribute sets: unknown (empty) is a wildcard, otherwise keep the overlap."""
    if not a:
        return b
    if not b:
        return a
    return a & b


def _clash(a: frozenset[str], b: frozenset[str]) -> bool:
    return bool(a) and bool(b) and not (a & b)


def _is_person(mention: SieveMention) -> bool:
    return not mention.is_pronoun and any(t.lower() in PERSON_NER_TYPES for t in mention.ner_types)


def _nested(a: SieveMention, b: SieveMention) -> bool:
    """True if one span contains the other in the same sentence and they do not share a known head token."""
    if a.sentence_index != b.sentence_index:
        return False
    if not ((a.start <= b.start and b.end <= a.end) or (b.start <= a.start and a.end <= b.end)):
        return False
    return a.head is None or b.head is None or a.head.start != b.head.start


@dataclass
class MentionCluster:
    """A coreference cluster: its mentions in mention order and their accumulated agreement attributes."""

    mentions: list[SieveMention]
    genders: frozenset[str] = frozenset()
    numbers: frozenset[str] = frozenset()
    animacies: frozenset[str] = frozenset()
    ner_types: frozenset[str] = frozenset()
    persons: frozenset[str] = frozenset()
    speakers: frozenset[str] = frozenset()
    _canonical: SieveMention | None = field(default=None, init=False, repr=False)

    @classmethod
    def of(cls, mention: SieveMention) -> MentionCluster:
        """A singleton cluster carrying ``mention``'s attributes."""
        return cls(
            mentions=[mention],
            genders=mention.genders,
            numbers=mention.numbers,
            animacies=mention.animacies,
            ner_types=mention.ner_types,
            persons=mention.persons,
            speakers=mention.speakers,
        )

    @property
    def is_collective(self) -> bool:
        """True if any mention is a collective organization."""
        return any(m.is_collective for m in self.mentions)

    @property
    def plural_only_from_they(self) -> bool:
        """True if every mention that makes this cluster plural is a ``they``-family pronoun."""
        plural = [m for m in self.mentions if "Plur" in m.numbers]
        return bool(plural) and all(m.is_pronoun and m.text.lower() in PLURAL_THEY_PRONOUNS for m in plural)

    @property
    def canonical(self) -> SieveMention:
        """The longest proper noun, else the longest entity, else the earliest mention (ties go to the earliest)."""
        if self._canonical is None:
            self._canonical = self._pick_canonical()
        return self._canonical

    def _pick_canonical(self) -> SieveMention:
        for group in (
            [m for m in self.mentions if m.is_proper],
            [m for m in self.mentions if m.is_entity],
        ):
            if group:
                return min(group, key=lambda m: (-(m.end - m.start), m.index))
        return self.mentions[0]

    def absorb(self, other: MentionCluster) -> None:
        """Merge ``other`` into this cluster."""
        self.numbers = _merged_numbers(self, other)
        self.mentions = sorted([*self.mentions, *other.mentions], key=lambda m: m.index)
        self.genders = _narrow(self.genders, other.genders)
        self.animacies = _narrow(self.animacies, other.animacies)
        self.ner_types = self.ner_types | other.ner_types
        self.persons = self.persons | other.persons
        self.speakers = self.speakers | other.speakers
        self._canonical = None


class CorefState:
    """Union-Find over mention positions with one ``MentionCluster`` per root."""

    def __init__(self, mentions: Sequence[SieveMention], language_code: str = "en") -> None:
        self.mentions: list[SieveMention] = list(mentions)
        self._parent: list[int] = list(range(len(self.mentions)))
        self._clusters: dict[int, MentionCluster] = {i: MentionCluster.of(m) for i, m in enumerate(self.mentions)}
        self.language_code = language_code
        self._person_titles = get_language(language_code).common_person_titles

    def find(self, i: int) -> int:
        """Return the root of mention ``i``'s cluster (the position of its earliest mention)."""
        root = i
        while self._parent[root] != root:
            root = self._parent[root]
        while self._parent[i] != root:
            self._parent[i], i = root, self._parent[i]
        return root

    def cluster_of(self, i: int) -> MentionCluster:
        """Return the cluster that contains mention ``i``."""
        return self._clusters[self.find(i)]

    def clusters(self) -> list[MentionCluster]:
        """Return every cluster, ordered by its earliest mention."""
        return [self._clusters[root] for root in sorted(self._clusters)]

    def can_merge(self, i: int, j: int) -> bool:
        """Return True if the clusters of mentions ``i`` and ``j`` may merge (always True for the same cluster)."""
        a, b = self.find(i), self.find(j)
        if a == b:
            return True
        return not self._clusters_clash(self._clusters[a], self._clusters[b])

    def merge(self, i: int, j: int) -> bool:
        """Merge the clusters of mentions ``i`` and ``j``; return False and change nothing if they clash."""
        a, b = self.find(i), self.find(j)
        if a == b:
            return True
        if self._clusters_clash(self._clusters[a], self._clusters[b]):
            return False
        root, child = min(a, b), max(a, b)
        self._clusters[root].absorb(self._clusters.pop(child))
        self._parent[child] = root
        return True

    def _clusters_clash(self, a: MentionCluster, b: MentionCluster) -> bool:
        if _clash(a.genders, b.genders) or _clash(a.animacies, b.animacies):
            return True
        if _clash(a.numbers, b.numbers) and not _collective_they(a, b) and not _collective_they(b, a):
            return True
        if _gendered_meets_inanimate(a, b) or _gendered_meets_inanimate(b, a):
            return True
        for ma in a.mentions:
            for mb in b.mentions:
                if _nested(ma, mb) or self._incompatible_persons(ma, mb):
                    return True
        return False

    def _incompatible_persons(self, a: SieveMention, b: SieveMention) -> bool:
        if not (_is_person(a) and _is_person(b)):
            return False
        return is_incompatible_person_pair(1, "PROPN", a.text, 1, "PROPN", b.text, self._person_titles)


def _collective_they(collective: MentionCluster, other: MentionCluster) -> bool:
    return collective.is_collective and other.plural_only_from_they


def _gendered_meets_inanimate(gendered: MentionCluster, other: MentionCluster) -> bool:
    """True if ``gendered`` holds a he/she-family pronoun and ``other`` has only inanimate non-pronoun mentions."""
    if not any(m.is_pronoun and m.text.lower() in GENDERED_PRONOUNS for m in gendered.mentions):
        return False
    nominals = [m for m in other.mentions if not m.is_pronoun]
    return bool(nominals) and all(m.animacies == {"inanimate"} for m in nominals)


def _merged_numbers(a: MentionCluster, b: MentionCluster) -> frozenset[str]:
    """Narrow numbers; a ``Sing``/``Plur`` clash only merges via the collective/``they`` exception and keeps the
    collective side's number, so ``they`` never makes the merged cluster plural."""
    if _clash(a.numbers, b.numbers):
        return a.numbers if _collective_they(a, b) else b.numbers
    return _narrow(a.numbers, b.numbers)
