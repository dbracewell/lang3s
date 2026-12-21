"""Precise-constructs sieves for the multi-pass sieve coreference resolver.

Each pass links structurally explicit aliases and mutates the ``CorefState`` in place:

- ``appositive_match``: ``Boris Johnson, the prime minister,`` (an ``appos`` dependent of the head, or a
  comma-delimited NP right after the mention; coordinated lists are skipped).
- ``predicate_nominative_match``: ``Boris Johnson is the prime minister`` (subject and ``attr`` complement of a ``be``
  copula), unless the copula is negated or carries a modal auxiliary.
- ``acronym_match``: ``BBB`` and ``Better Business Bureau`` (dynamic initials or the language's acronym expansions).
- ``demonym_match``: ``French`` and ``France`` (the language's demonym table).

Every merge goes through ``CorefState.merge``, so cluster clashes and i-within-i still block it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator

from lang3s.nlp.language import get_language
from lang3s.nlp.schema import Metadata, TextAnnotation

from .sieve_mentions import SieveMention
from .sieve_state import CorefState

__all__ = [
    "acronym_match",
    "appositive_match",
    "demonym_match",
    "predicate_nominative_match",
]

# Dependency relations that join list items rather than appositions
COORDINATION_DEPS = frozenset({"conj", "cc"})
# Subject relations of a copular clause
SUBJECT_DEPS = frozenset({"nsubj", "nsubjpass"})
# Complement relation of a copular clause (spaCy attaches the predicate nominal to the copula as ``attr``)
COMPLEMENT_DEPS = frozenset({"attr"})
# Modal auxiliaries that make a copular predicate hypothetical
MODAL_WORDS = frozenset({"might", "would", "could", "may", "should", "must", "can", "will", "shall"})
# Function words skipped when reading the initials of a multi-word name
ACRONYM_FUNCTION_WORDS = frozenset({"of", "the", "and", "for", "&", "in", "on", "at", "to", "a", "an"})
# Articles an acronym mention may start with (``the EU``)
ACRONYM_ARTICLES = frozenset({"the", "a", "an"})


def _norm(token: TextAnnotation) -> str:
    return token.content.lower().rstrip(".")


def _relation(token: TextAnnotation) -> str:
    return token.get(Metadata.RELATION) or ""


def _is_punct(token: TextAnnotation) -> bool:
    return token.value == "PUNCT" or _relation(token) == "punct"


def _dependents(head: TextAnnotation) -> Iterator[TextAnnotation]:
    """The tokens of ``head``'s sentence that attach directly to ``head``."""
    for token in head.owner.tokens:
        if token.sentence_index == head.sentence_index and token.start != head.start:
            if token.get(Metadata.HEAD) == head.start:
                yield token


def _non_pronouns(state: CorefState) -> list[SieveMention]:
    return [m for m in state.mentions if not m.is_pronoun]


def _merge_candidates(state: CorefState, mentions: list[SieveMention], pairs: Iterable[tuple[int, int]]) -> None:
    """Merge each candidate pair of positions in ``mentions``, in the order (later position, earlier position)."""
    ordered = sorted({(max(a, b), min(a, b)) for a, b in pairs if a != b})
    for later_pos, earlier_pos in ordered:
        state.merge(mentions[earlier_pos].index, mentions[later_pos].index)


def _merge_within_sentences(state: CorefState, linked: Callable[[SieveMention, SieveMention], bool]) -> None:
    """Try to merge every pair of distinct non-pronoun mentions in the same sentence that ``linked`` accepts."""
    mentions = _non_pronouns(state)
    by_sentence: dict[int, list[int]] = defaultdict(list)
    for pos, mention in enumerate(mentions):
        by_sentence[mention.sentence_index].append(pos)
    pairs: list[tuple[int, int]] = []
    for positions in by_sentence.values():
        for later_idx, later_pos in enumerate(positions):
            later = mentions[later_pos]
            for earlier_pos in positions[:later_idx]:
                earlier = mentions[earlier_pos]
                if linked(earlier, later) or linked(later, earlier):
                    pairs.append((earlier_pos, later_pos))
    _merge_candidates(state, mentions, pairs)


# ---------------------------------------------------------------------------------------------------------------------
# Appositive
# ---------------------------------------------------------------------------------------------------------------------


def _is_appositive(np: SieveMention, appos: SieveMention) -> bool:
    """True if ``appos`` follows ``np`` in its sentence and is its apposition."""
    np_head, appos_head = np.head, appos.head
    if np_head is None or appos_head is None or np.sentence_index != appos.sentence_index:
        return False
    if appos.start < np.end:
        return False
    if _relation(np_head) in COORDINATION_DEPS or _relation(appos_head) in COORDINATION_DEPS:
        return False
    if _relation(appos_head) == "appos" and appos_head.get(Metadata.HEAD) == np_head.start:
        return True
    return _comma_delimited(np, appos)


def _comma_delimited(np: SieveMention, appos: SieveMention) -> bool:
    """``<np> , <appos>`` followed by a comma or the end of the sentence, and not the start of a list."""
    assert appos.head is not None
    tokens = appos.head.owner.tokens
    if appos.start != np.end + 1 or tokens[np.end].content != ",":
        return False
    sentence_end = appos.head.sentence.end
    if appos.end >= sentence_end:
        return True
    closer = tokens[appos.end]
    if closer.content == ",":
        follower = tokens[appos.end + 1] if appos.end + 1 < sentence_end else None
        return follower is None or _relation(follower) not in COORDINATION_DEPS
    return _is_punct(closer) and closer.content != ","


def appositive_match(state: CorefState) -> None:
    """Merge a noun phrase with its apposition (``Boris Johnson, the prime minister,``)."""
    _merge_within_sentences(state, lambda a, b: a.start <= b.start and _is_appositive(a, b))


# ---------------------------------------------------------------------------------------------------------------------
# Predicate nominative
# ---------------------------------------------------------------------------------------------------------------------


def _is_hypothetical_or_negated(copula: TextAnnotation) -> bool:
    for dependent in _dependents(copula):
        if _relation(dependent) == "neg":
            return True
        if _relation(dependent) == "aux" and dependent.get(Metadata.TAG) == "MD" and _norm(dependent) in MODAL_WORDS:
            return True
    return False


def _copula_of(subject: SieveMention, complement: SieveMention) -> TextAnnotation | None:
    """The ``be`` token that ``subject`` and ``complement`` both attach to as subject and ``attr`` complement."""
    s_head, c_head = subject.head, complement.head
    if s_head is None or c_head is None or subject.sentence_index != complement.sentence_index:
        return None
    if _relation(s_head) not in SUBJECT_DEPS or _relation(c_head) not in COMPLEMENT_DEPS:
        return None
    copula_index = s_head.get(Metadata.HEAD)
    if copula_index is None or c_head.get(Metadata.HEAD) != copula_index:
        return None
    copula = s_head.owner.tokens[copula_index]
    return copula if copula.get(Metadata.LEMMA) == "be" else None


def _is_predicate_nominative(subject: SieveMention, complement: SieveMention) -> bool:
    copula = _copula_of(subject, complement)
    return copula is not None and not _is_hypothetical_or_negated(copula)


def predicate_nominative_match(state: CorefState) -> None:
    """Merge the subject and nominal complement of an affirmative, non-modal ``be`` (``X is the prime minister``)."""
    _merge_within_sentences(state, _is_predicate_nominative)


# ---------------------------------------------------------------------------------------------------------------------
# Acronym
# ---------------------------------------------------------------------------------------------------------------------


def _acronym(text: str) -> str | None:
    """The acronym a mention names: a single all-caps word of at least two letters (periods allowed, as in ``U.S.``),
    optionally after leading articles (``the EU``). ``None`` for any other mention."""
    words = text.split()
    while len(words) > 1 and words[0].lower() in ACRONYM_ARTICLES:
        words = words[1:]
    if len(words) != 1:
        return None
    letters = words[0].replace(".", "")
    return words[0] if len(letters) >= 2 and letters.isalpha() and letters.isupper() else None


def _initials(text: str) -> str | None:
    """Initials of a multi-word name whose content words are all capitalized, else ``None``."""
    words = [w for w in text.split() if w.lower() not in ACRONYM_FUNCTION_WORDS]
    if len(words) < 2 or not all(w[:1].isupper() for w in words):
        return None
    return "".join(w[0] for w in words)


def acronym_match(state: CorefState) -> None:
    """Merge an all-caps acronym with the capitalized name it abbreviates (``BBB`` and ``Better Business Bureau``)."""
    expansions = get_language(state.language_code).acronym_expansions
    mentions = _non_pronouns(state)
    by_initials: dict[str, list[int]] = defaultdict(list)
    by_capitalized_text: dict[str, list[int]] = defaultdict(list)
    for pos, mention in enumerate(mentions):
        initials = _initials(mention.text)
        if initials is not None:
            by_initials[initials].append(pos)
        if mention.text[:1].isupper():
            by_capitalized_text[mention.text.lower()].append(pos)
    pairs: list[tuple[int, int]] = []
    for pos, mention in enumerate(mentions):
        acronym = _acronym(mention.text)
        if acronym is None:
            continue
        pairs.extend((pos, other) for other in by_initials.get(acronym.replace(".", ""), ()))
        expansion = expansions.get(acronym.lower())
        if expansion is not None:
            pairs.extend((pos, other) for other in by_capitalized_text.get(expansion, ()))
    _merge_candidates(state, mentions, pairs)


# ---------------------------------------------------------------------------------------------------------------------
# Demonym
# ---------------------------------------------------------------------------------------------------------------------


def demonym_match(state: CorefState) -> None:
    """Merge a demonym with every mention of the place it names (``French`` and ``France``)."""
    demonyms = get_language(state.language_code).demonyms
    if not demonyms:
        return
    mentions = _non_pronouns(state)
    by_text: dict[str, list[int]] = defaultdict(list)
    for pos, mention in enumerate(mentions):
        by_text[mention.text.lower()].append(pos)
    pairs: list[tuple[int, int]] = []
    for pos, demonym in enumerate(mentions):
        for place in demonyms.get(demonym.text.lower(), ()):
            pairs.extend((pos, other) for other in by_text.get(place, ()))
    _merge_candidates(state, mentions, pairs)
