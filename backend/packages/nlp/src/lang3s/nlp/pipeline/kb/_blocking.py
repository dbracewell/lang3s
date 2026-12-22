"""Surface-form normalization, blocking-key generation, and canonical display name selection."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable

from lang3s.nlp.pipeline.coref.person_names import PERSON_HONORIFICS

_DOTTED_ACRONYM_RE = re.compile(r"(?i)\b(?:[a-z]\.){2,}")
_POSSESSIVE_RE = re.compile(r"(?:'s|\u2019s)\b", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^\w\s]+")

_HONORIFICS = (PERSON_HONORIFICS - {"jr", "sr"}) | frozenset(
    {
        "professor",
        "reverend",
        "sen",
        "senator",
        "rep",
        "gov",
        "governor",
        "pres",
        "president",
        "hon",
        "lord",
        "lady",
        "dame",
    }
)

_CORPORATE_AND_GENERATIONAL_SUFFIXES = frozenset(
    {
        "inc",
        "incorporated",
        "llc",
        "ltd",
        "limited",
        "corp",
        "corporation",
        "co",
        "company",
        "plc",
        "gmbh",
        "ag",
        "sa",
        "lp",
        "llp",
        "jr",
        "sr",
    }
)

_ACRONYM_STOPWORDS = frozenset({"of", "the", "and", "for", "in", "on", "at", "to", "a", "an"})

_PRONOUNS = frozenset(
    {
        "i",
        "me",
        "my",
        "mine",
        "myself",
        "you",
        "your",
        "yours",
        "yourself",
        "yourselves",
        "he",
        "him",
        "his",
        "himself",
        "she",
        "her",
        "hers",
        "herself",
        "it",
        "its",
        "itself",
        "we",
        "us",
        "our",
        "ours",
        "ourselves",
        "they",
        "them",
        "their",
        "theirs",
        "themselves",
        "who",
        "whom",
        "whose",
        "which",
        "that",
        "this",
        "these",
        "those",
    }
)


def is_pronoun_surface(text: str) -> bool:
    """Return True if ``text`` is a standalone pronoun surface form."""
    cleaned = text.strip().lower().rstrip(".")
    return cleaned in _PRONOUNS


def normalize_surface_form(text: str) -> str:
    """Normalize a surface form for blocking and lexical comparison.

    Lowercases text, collapses dotted acronyms (e.g. ``U.N.`` -> ``un``), strips punctuation,
    leading ``the`` and honorifics, and trailing corporate/generational suffixes.
    """
    if not text:
        return ""
    collapsed = _DOTTED_ACRONYM_RE.sub(lambda m: m.group(0).replace(".", ""), text)
    collapsed = _POSSESSIVE_RE.sub("", collapsed)
    cleaned = _NON_ALNUM_RE.sub(" ", collapsed.lower())
    tokens = [tok for tok in cleaned.split() if tok]
    if not tokens:
        return ""

    # Strip leading articles/honorifics while preserving at least one token.
    start = 0
    while start < len(tokens) - 1 and (tokens[start] == "the" or tokens[start] in _HONORIFICS):
        start += 1

    # Strip trailing corporate and generational suffixes while preserving at least one token.
    end = len(tokens)
    while end - start > 1 and tokens[end - 1] in _CORPORATE_AND_GENERATIONAL_SUFFIXES:
        end -= 1

    return " ".join(tokens[start:end])


def extract_acronym(normalized_name: str) -> str | None:
    """Compute an acronym key for a multi-word normalized name (e.g. ``united nations`` -> ``un``)."""
    tokens = normalized_name.split()
    if len(tokens) < 2:
        return None
    significant = [tok for tok in tokens if tok not in _ACRONYM_STOPWORDS]
    source = significant if len(significant) >= 2 else tokens
    acronym = "".join(tok[0] for tok in source if tok)
    return acronym if len(acronym) >= 2 else None


def generate_blocking_keys(surface_form: str) -> list[str]:
    """Generate normalized blocking keys for a surface form.

    Produces:
    - the normalized full name,
    - the surname / head-token key (last token) for multi-word names, and
    - the acronym key for multi-word names (e.g. ``"United Nations"`` -> ``"un"``).
    """
    normalized = normalize_surface_form(surface_form)
    if not normalized:
        return []

    keys: list[str] = [normalized]
    tokens = normalized.split()
    if len(tokens) >= 2:
        head_token = tokens[-1]
        if len(head_token) >= 2 and head_token not in keys:
            keys.append(head_token)
        acronym = extract_acronym(normalized)
        if acronym and acronym not in keys:
            keys.append(acronym)

    return keys


def generate_blocking_keys_for_aliases(aliases: Iterable[str]) -> list[str]:
    """Generate deduplicated blocking keys across all provided surface forms."""
    seen: set[str] = set()
    result: list[str] = []
    for alias in aliases:
        for key in generate_blocking_keys(alias):
            if key not in seen:
                seen.add(key)
                result.append(key)
    return result


def _is_acronym_like(name: str) -> bool:
    stripped = re.sub(r"[\s.]+", "", name)
    return bool(stripped) and stripped.isalpha() and stripped.isupper() and len(stripped) <= 6


def select_canonical_name(names: Iterable[str]) -> str:
    """Select the preferred canonical display name from a collection of surface forms.

    Prefers multi-word proper names over single-word surnames or short all-caps acronyms,
    breaking ties by proper capitalization, length, frequency, and alphabetical order.
    """
    cleaned = [n.strip() for n in names if n and n.strip() and not is_pronoun_surface(n)]
    if not cleaned:
        fallback = [n.strip() for n in names if n and n.strip()]
        return fallback[0] if fallback else ""

    freq = Counter(cleaned)
    unique = list(dict.fromkeys(cleaned))

    def _rank(name: str) -> tuple[int, int, int, int, int, str]:
        norm_tokens = normalize_surface_form(name).split()
        is_multi_word = len(norm_tokens) >= 2
        acronym_like = _is_acronym_like(name)
        has_upper = any(ch.isupper() for ch in name)
        return (
            0 if (is_multi_word and not acronym_like) else 1,
            1 if acronym_like else 0,
            0 if has_upper else 1,
            -len(norm_tokens),
            -len(name),
            f"{-freq[name]:010d}:{name}",
        )

    return min(unique, key=_rank)
