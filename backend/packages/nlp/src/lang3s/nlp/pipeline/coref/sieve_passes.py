"""Exact and Relaxed Exact String Match sieves for the multi-pass sieve coreference resolver.

``exact_string_match`` merges non-pronoun mentions whose normalized text is identical. Matching is case-insensitive
except for tokens that change meaning in lower case (``US``, ``IT``, ``WHO``, ``May``, ``AM``, ``PM``), which must keep
their exact casing. ``relaxed_exact_string_match`` first drops relative clauses and prepositional phrases that follow
the syntactic head (``the man who left`` becomes ``the man``) and then matches the same way. Both passes mutate the
``CorefState`` in place and never force a merge that the state's clash rules block.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence

from lang3s.nlp.schema import Document, Metadata, TextAnnotation

from .sieve_head_match import proper_head_noun_match, relaxed_head_match, strict_head_match
from .sieve_mentions import SieveMention
from .sieve_precise import (
    acronym_match,
    appositive_match,
    demonym_match,
    predicate_nominative_match,
    role_appositive_match,
)
from .sieve_pronouns import speaker_discourse_pass
from .sieve_state import CorefState

__all__ = ["exact_string_match", "relaxed_exact_string_match", "run_sieve_stage"]

# Tokens whose lower-cased form is an unrelated word, so they only match with identical casing
CASE_SENSITIVE_TOKENS = frozenset({"us", "it", "who", "may", "am", "pm"})
# Dependents of the head that start a post-modifier the relaxed sieve strips
POST_MODIFIER_DEPS = frozenset({"relcl", "acl", "acl:relcl", "prep"})


def _normalize(words: Sequence[str]) -> tuple[str, ...]:
    return tuple(w if w.lower() in CASE_SENSITIVE_TOKENS else w.lower() for w in words)


def _exact_key(mention: SieveMention) -> tuple[str, ...]:
    return _normalize(mention.text.split())


def _relaxed_tokens(mention: SieveMention) -> list[TextAnnotation] | None:
    """The mention's tokens up to the first post-modifier after its head, or ``None`` without a head token."""
    head = mention.head
    if head is None:
        return None
    tokens = head.owner.tokens[mention.start : mention.end]
    by_index = {t.start: t for t in tokens}
    cut = mention.end
    for token in tokens:
        if token.start <= head.start or token.start >= cut:
            continue
        if _attaches_post_modifier(token, head, by_index):
            cut = token.start
    kept = [t for t in tokens if t.start < cut]
    while kept and (kept[-1].value == "PUNCT" or kept[-1].get(Metadata.RELATION) == "punct"):
        kept.pop()
    return kept


def _attaches_post_modifier(token: TextAnnotation, head: TextAnnotation, by_index: dict[int, TextAnnotation]) -> bool:
    """True if ``token`` sits in a post-modifier subtree hanging off ``head`` within the mention span."""
    current: TextAnnotation | None = token
    visited: set[int] = set()
    while current is not None and current.start not in visited:
        visited.add(current.start)
        parent = current.get(Metadata.HEAD)
        if parent == head.start:
            return current.get(Metadata.RELATION) in POST_MODIFIER_DEPS and current.start > head.start
        current = by_index.get(parent) if parent is not None else None
    return False


def _relaxed_key(mention: SieveMention) -> tuple[str, ...]:
    tokens = _relaxed_tokens(mention)
    if not tokens:
        return _exact_key(mention)
    return _normalize([t.content for t in tokens])


def _merge_matching(state: CorefState, key: Callable[[SieveMention], tuple[str, ...]]) -> None:
    """Merge each non-pronoun mention into the earliest compatible earlier mention with the same key."""
    groups: dict[tuple[str, ...], list[SieveMention]] = defaultdict(list)
    for mention in state.mentions:
        if mention.is_pronoun:
            continue
        k = key(mention)
        if not k:
            continue
        for earlier in groups[k]:
            if state.merge(earlier.index, mention.index):
                break
        groups[k].append(mention)


def exact_string_match(state: CorefState) -> None:
    """Merge non-pronoun mentions with identical normalized text (exact casing for ambiguous tokens)."""
    _merge_matching(state, _exact_key)


def relaxed_exact_string_match(state: CorefState) -> None:
    """Merge non-pronoun mentions whose text matches once post-head relative clauses and PPs are dropped."""
    _merge_matching(state, _relaxed_key)


def run_sieve_stage(state: CorefState, document: Document) -> None:
    """Run the speaker/discourse pass and the deterministic nominal sieves on ``state``, in pipeline order."""
    speaker_discourse_pass(state, document)
    exact_string_match(state)
    relaxed_exact_string_match(state)
    appositive_match(state)
    predicate_nominative_match(state)
    role_appositive_match(state)
    acronym_match(state)
    demonym_match(state)
    strict_head_match(state)
    proper_head_noun_match(state)
    relaxed_head_match(state)
