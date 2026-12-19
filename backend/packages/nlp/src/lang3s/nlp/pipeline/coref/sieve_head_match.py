"""Strict, Proper and Relaxed Head Match sieves for the multi-pass sieve coreference resolver.

- ``strict_head_match``: the anaphor's head equals the head of a mention in the antecedent cluster and every content
  word of the anaphor appears in that cluster (``The new bank`` ... ``The bank``).
- ``proper_head_noun_match``: two proper-noun mentions share their head word and have compatible entity types
  (``Senator Barack Obama`` ... ``Obama``, ``Eliot Spitzer`` ... ``Mr. Spitzer``).
- ``relaxed_head_match``: the anaphor's head appears anywhere in a typed antecedent cluster, the entity types agree and
  word inclusion holds (``Silicon Valley Bank`` ... ``the bank``, ``Ford Motor Company`` ... ``Ford``).

All three share ``modifiers_compatible``, which rejects conflicting numeric, directional, geographic and proper-name
pre-head modifiers (``North Korea`` vs ``South Korea``, ``First National Bank`` vs ``Second National Bank``).

Only the earliest mention of each cluster acts as an anaphor, in mention order. Its candidate antecedents are the
earlier non-pronoun mentions of the same sentence (left to right), then those of the preceding sentences, closest
sentence first. The first candidate whose cluster passes the sieve and merges through ``CorefState.merge`` wins, so
cluster clashes and i-within-i still block a merge; the strict pass also refuses nested mentions that share a head.
An ambiguous surname is left unmerged: a bare surname or a title plus a surname (``Smith``, ``Coach Smith``) whose
surname is shared by two or more earlier clusters, compatible with it, that name persons with different given names
(``John Smith`` and ``Mary Smith``). A gendered honorific that rules out all but one of them (``Mrs. Smith``) resolves.
The rule is the public ``ambiguous_surname``, which the hybrid neural pass's anaphor examples share.
Every nominal of a cluster is indexed under the head words (or words, for the relaxed pass) of the cluster's eligible
mentions, by sentence, so each anaphor walks only the earlier nominals of clusters that can match, in traversal order.
"""

from __future__ import annotations

import re
from bisect import bisect_right, insort
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from functools import cache

from lang3s.nlp.language import get_language
from lang3s.nlp.schema import Metadata, TextAnnotation

from .person_names import PERSON_HONORIFICS, person_name_words
from .sieve_mentions import SieveMention
from .sieve_state import CorefState, MentionCluster

__all__ = [
    "ambiguous_surname",
    "language_person_titles",
    "modifiers_compatible",
    "proper_head_noun_match",
    "relaxed_head_match",
    "strict_head_match",
]

# Coarse POS tags of function words that never count as content words
FUNCTION_POS = frozenset({"DET", "ADP", "PRON", "CCONJ", "PART", "PUNCT"})
# Cardinal and ordinal number words that act as numeric modifiers
NUMBER_WORDS = frozenset(
    {
        *("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"),
        *("thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty"),
        *("forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "million", "billion"),
        *("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"),
        *("eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth"),
        *("eighteenth", "nineteenth", "twentieth", "thirtieth", "fortieth", "fiftieth", "hundredth", "thousandth"),
    }
)
# Digit-based numbers (``2019``, ``3.5``) and ordinals (``1st``, ``22nd``)
NUMBER_PATTERN = re.compile(r"\d[\d,.]*|\d+(st|nd|rd|th)")
# Compass and relative-position words that distinguish otherwise identical names
DIRECTIONAL_WORDS = frozenset(
    {
        *("north", "south", "east", "west", "northeast", "northwest", "southeast", "southwest"),
        *("northern", "southern", "eastern", "western", "northeastern", "northwestern", "southeastern"),
        *("southwestern", "upper", "lower", "inner", "outer"),
    }
)
# Token entity types of geographic modifiers
GEOGRAPHIC_ENT_TYPES = frozenset({"GPE", "LOC"})


def _norm(token: TextAnnotation) -> str:
    return token.content.lower().rstrip(".") or token.content.lower()


def _tokens(mention: SieveMention) -> list[TextAnnotation]:
    if mention.head is None:
        return []
    return list(mention.head.owner.tokens[mention.start : mention.end])


def _words(mention: SieveMention) -> frozenset[str]:
    return frozenset(_norm(t) for t in _tokens(mention))


def _content_words(mention: SieveMention) -> frozenset[str]:
    return frozenset(_norm(t) for t in _tokens(mention) if not t.is_stopword and t.value not in FUNCTION_POS)


def _head_word(mention: SieveMention) -> str:
    return _norm(mention.head) if mention.head is not None else ""


def _modifier_categories(token: TextAnnotation, word: str, titles: frozenset[str]) -> list[str]:
    """The modifier categories of one pre-head word (possibly several, possibly none)."""
    categories: list[str] = []
    if token.value == "NUM" or word in NUMBER_WORDS or NUMBER_PATTERN.fullmatch(word):
        categories.append("numeric")
    if word in DIRECTIONAL_WORDS:
        categories.append("directional")
    if token.get(Metadata.ENT_TYPE) in GEOGRAPHIC_ENT_TYPES:
        categories.append("geographic")
    if token.value == "PROPN" and word not in titles and word not in PERSON_HONORIFICS:
        categories.append("proper")
    return categories


def _modifiers(mention: SieveMention, titles: frozenset[str]) -> dict[str, set[str]]:
    """The mention's pre-head modifier words, by category."""
    modifiers: dict[str, set[str]] = defaultdict(set)
    head = mention.head
    for token in _tokens(mention):
        if head is not None and token.start < head.start:
            word = _norm(token)
            for category in _modifier_categories(token, word, titles):
                modifiers[category].add(word)
    return modifiers


@cache
def language_person_titles(language: str) -> frozenset[str]:
    """The language's person role titles, lowercased and without a trailing period (cached per language)."""
    return frozenset(t.lower().rstrip(".") for t in get_language(language).common_person_titles)


def _person_titles(mention: SieveMention) -> frozenset[str]:
    return language_person_titles(mention.head.document.language if mention.head is not None else "en")


def _modifiers_fit(anaphor: dict[str, set[str]], cluster: dict[str, set[str]]) -> bool:
    return all(not cluster.get(category) or words <= cluster[category] for category, words in anaphor.items())


def _cluster_modifiers(cluster: MentionCluster, titles: frozenset[str]) -> dict[str, set[str]]:
    modifiers: dict[str, set[str]] = defaultdict(set)
    for mention in cluster.mentions:
        for category, words in _modifiers(mention, titles).items():
            modifiers[category] |= words
    return modifiers


def modifiers_compatible(anaphor: SieveMention, antecedent: MentionCluster) -> bool:
    """False if, in one modifier category, both sides have modifiers and the anaphor's are not all in the cluster's."""
    titles = _person_titles(anaphor)
    return _modifiers_fit(_modifiers(anaphor, titles), _cluster_modifiers(antecedent, titles))


def _types_compatible(a: frozenset[str], b: frozenset[str]) -> bool:
    return not a or not b or bool(a & b)


def _nominals(mentions: Iterable[SieveMention]) -> list[SieveMention]:
    return [m for m in mentions if not m.is_pronoun and m.head is not None]


def _contains(a: SieveMention, b: SieveMention) -> bool:
    return a.start <= b.start and b.end <= a.end


def _any_nested(a: MentionCluster, b: MentionCluster) -> bool:
    """True if a mention of ``a`` and a mention of ``b`` are nested in the same sentence, whatever their heads."""
    return any(
        x.sentence_index == y.sentence_index and (_contains(x, y) or _contains(y, x))
        for x in a.mentions
        for y in b.mentions
    )


@dataclass(frozen=True)
class _ClusterFeatures:
    """The word-level view of a candidate cluster that the head-match predicates test."""

    heads: frozenset[str]
    proper_heads: frozenset[str]
    words: frozenset[str]
    modifiers: dict[str, set[str]]

    @classmethod
    def of(cls, cluster: MentionCluster, titles: frozenset[str]) -> _ClusterFeatures:
        nominals = _nominals(cluster.mentions)
        return cls(
            heads=frozenset(_head_word(m) for m in nominals),
            proper_heads=frozenset(_head_word(m) for m in nominals if m.is_proper),
            words=frozenset().union(*(_words(m) for m in nominals)),
            modifiers=_cluster_modifiers(cluster, titles),
        )


def _fits(anaphor: SieveMention, features: _ClusterFeatures) -> bool:
    return _modifiers_fit(_modifiers(anaphor, _person_titles(anaphor)), features.modifiers)


# A head-match predicate over the anaphor, its own cluster, the candidate cluster and the candidate's features
Matcher = Callable[[SieveMention, MentionCluster, MentionCluster, _ClusterFeatures], bool]


def _strict(anaphor: SieveMention, own: MentionCluster, cluster: MentionCluster, features: _ClusterFeatures) -> bool:
    if _head_word(anaphor) not in features.heads or not _content_words(anaphor) <= features.words:
        return False
    return _fits(anaphor, features) and not _any_nested(own, cluster)


def _proper(anaphor: SieveMention, own: MentionCluster, cluster: MentionCluster, features: _ClusterFeatures) -> bool:
    if not anaphor.is_proper or _head_word(anaphor) not in features.proper_heads:
        return False
    return _types_compatible(anaphor.ner_types, cluster.ner_types) and _fits(anaphor, features)


def _relaxed(anaphor: SieveMention, own: MentionCluster, cluster: MentionCluster, features: _ClusterFeatures) -> bool:
    if not cluster.ner_types or not _types_compatible(anaphor.ner_types, cluster.ner_types):
        return False
    if _head_word(anaphor) not in features.words or not _content_words(anaphor) <= features.words:
        return False
    return _fits(anaphor, features)


class _CandidateIndex:
    """Clusters indexed by key, with every nominal of a cluster filed under each key of its eligible nominals.

    Entries are grouped by sentence and kept sorted by ``(start, index)``, so the earlier nominals of the matching
    clusters can be walked in traversal order without touching later sentences. Keys and features are kept per
    cluster root and refreshed on merge.
    """

    def __init__(
        self,
        state: CorefState,
        keys: Callable[[SieveMention], frozenset[str]],
        eligible: Callable[[SieveMention], bool],
    ) -> None:
        self._state = state
        self._keys: dict[int, frozenset[str]] = {}
        self._features: dict[int, _ClusterFeatures] = {}
        self._sentences: dict[str, list[int]] = defaultdict(list)
        self._entries: dict[tuple[str, int], list[tuple[int, int]]] = {}
        for cluster in state.clusters():
            root = cluster.mentions[0].index
            nominals = _nominals(cluster.mentions)
            self._keys[root] = frozenset().union(*(keys(m) for m in nominals if eligible(m)))
            for key in self._keys[root]:
                self._file(key, nominals)

    def _file(self, key: str, nominals: Iterable[SieveMention]) -> None:
        for mention in nominals:
            entries = self._entries.get((key, mention.sentence_index))
            if entries is None:
                entries = self._entries[(key, mention.sentence_index)] = []
                insort(self._sentences[key], mention.sentence_index)
            insort(entries, (mention.start, mention.index))

    def candidates(self, anaphor: SieveMention, key: str) -> Iterator[MentionCluster]:
        """Each other cluster filed under ``key``, once, in the traversal order of its earlier nominals.

        Same sentence first, then the closest preceding sentence; left to right within a sentence.
        """
        seen = {self._state.find(anaphor.index)}
        sentences = self._sentences.get(key, [])
        for pos in reversed(range(bisect_right(sentences, anaphor.sentence_index))):
            for _, i in self._entries[(key, sentences[pos])]:
                root = self._state.find(i)
                if i < anaphor.index and root not in seen:
                    seen.add(root)
                    yield self._state.cluster_of(root)

    def features(self, cluster: MentionCluster, titles: frozenset[str]) -> _ClusterFeatures:
        root = cluster.mentions[0].index
        if root not in self._features:
            self._features[root] = _ClusterFeatures.of(cluster, titles)
        return self._features[root]

    def merge(self, i: int, j: int) -> bool:
        """Merge the clusters of mentions ``i`` and ``j`` through the state and refile the merged cluster."""
        a, b = self._state.find(i), self._state.find(j)
        a_nominals, b_nominals = (_nominals(self._state.cluster_of(r).mentions) for r in (a, b))
        if not self._state.merge(i, j):
            return False
        a_keys, b_keys = self._keys.pop(a), self._keys.pop(b)
        for key in a_keys - b_keys:
            self._file(key, b_nominals)
        for key in b_keys - a_keys:
            self._file(key, a_nominals)
        self._keys[self._state.find(i)] = a_keys | b_keys
        self._features.pop(a, None)
        self._features.pop(b, None)
        return True


def _is_surname(mention: SieveMention, titles: frozenset[str]) -> bool:
    """True if ``mention`` is a proper noun whose only name word is its head (``Smith``, ``Coach Smith``)."""
    return mention.is_proper and person_name_words(mention.text, titles) == {_head_word(mention)}


def _given_names(cluster: MentionCluster, surname: str, titles: frozenset[str]) -> frozenset[str]:
    """The name words other than ``surname`` of the cluster's proper mentions headed by ``surname``."""
    names: set[str] = set()
    for mention in _nominals(cluster.mentions):
        if mention.is_proper and _head_word(mention) == surname:
            names |= person_name_words(mention.text, titles) - {surname}
    return frozenset(names)


def ambiguous_surname(
    state: CorefState, anaphor: SieveMention, clusters: Iterable[MentionCluster] | None = None
) -> bool:
    """True if ``anaphor`` is a surname shared by compatible candidate clusters naming different given names.

    The anaphor must be a bare surname or a title plus a surname (``Smith``, ``Coach Smith``). It is ambiguous when two
    or more of the candidate clusters that ``state.can_merge`` with it hold proper mentions headed by that surname with
    different given names (``John Smith`` and ``Mary Smith``).

    Args:
        state: The shared cluster state.
        anaphor: The mention looking for an antecedent.
        clusters: The candidate clusters; ``None`` scans every cluster of ``state``, other than the anaphor's own, with
            a mention before the anaphor.
    """
    titles = _person_titles(anaphor)
    if not _is_surname(anaphor, titles):
        return False
    surname = _head_word(anaphor)
    if clusters is None:
        own = state.find(anaphor.index)
        clusters = [
            cluster
            for cluster in state.clusters()
            if state.find(cluster.mentions[0].index) != own and any(m.index < anaphor.index for m in cluster.mentions)
        ]
    given = {
        names
        for cluster in clusters
        if state.can_merge(anaphor.index, cluster.mentions[0].index)
        and (names := _given_names(cluster, surname, titles))
    }
    return len(given) >= 2


def _run(
    state: CorefState,
    keys: Callable[[SieveMention], frozenset[str]],
    matches: Matcher,
    eligible: Callable[[SieveMention], bool] = lambda _: True,
) -> None:
    """Link each cluster's earliest eligible mention to the first matching earlier cluster that merges."""
    index = _CandidateIndex(state, keys, eligible)
    for anaphor in _nominals(state.mentions):
        if not eligible(anaphor) or state.find(anaphor.index) != anaphor.index:
            continue
        own = state.cluster_of(anaphor.index)
        titles = _person_titles(anaphor)
        if ambiguous_surname(state, anaphor, index.candidates(anaphor, _head_word(anaphor))):
            continue
        for cluster in index.candidates(anaphor, _head_word(anaphor)):
            if matches(anaphor, own, cluster, index.features(cluster, titles)) and index.merge(
                anaphor.index, cluster.mentions[0].index
            ):
                break


def strict_head_match(state: CorefState) -> None:
    """Merge a mention into an earlier cluster with a mention of the same head that contains all its content words.

    Never merges clusters with mentions nested in one another in the same sentence, even when they share a head.
    """
    _run(state, lambda m: frozenset({_head_word(m)}), _strict)


def proper_head_noun_match(state: CorefState) -> None:
    """Merge proper-noun mentions that share a head word, with compatible modifiers and entity types."""
    _run(state, lambda m: frozenset({_head_word(m)}), _proper, eligible=lambda m: m.is_proper)


def relaxed_head_match(state: CorefState) -> None:
    """Merge a mention whose head appears inside an earlier typed cluster that contains all its content words."""
    _run(state, _words, _relaxed)
