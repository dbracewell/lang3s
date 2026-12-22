"""Surface-form normalization, blocking-key generation, and canonical display name selection."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping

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


_NON_PROPER_LEADING_WORDS = frozenset(
    {
        "a",
        "an",
        "my",
        "your",
        "his",
        "her",
        "its",
        "our",
        "their",
        "this",
        "that",
        "these",
        "those",
        "some",
        "most",
        "all",
        "both",
        "many",
        "few",
        "several",
        "each",
        "every",
        "other",
        "another",
        "no",
        "any",
        "such",
        "how",
        "what",
        "which",
        "whose",
    }
)

_GENERIC_NOUNS = frozenset(
    {
        "company",
        "firm",
        "bank",
        "group",
        "government",
        "country",
        "nation",
        "state",
        "party",
        "leader",
        "people",
        "person",
        "man",
        "woman",
        "guy",
        "pair",
        "team",
        "side",
        "world",
        "market",
        "game",
        "games",
        "phone",
        "phones",
        "organisation",
        "organization",
        "corporation",
        "committee",
        "council",
        "ministry",
        "department",
        "agency",
        "office",
        "court",
        "police",
        "army",
        "military",
        "force",
        "forces",
        "sector",
        "industry",
        "city",
        "town",
        "region",
        "area",
        "place",
        "system",
        "network",
        "service",
        "report",
        "study",
        "plan",
        "deal",
        "project",
        "program",
        "programme",
        "giant",
        "retailer",
        "maker",
        "rival",
        "boss",
        "chief",
        "official",
        "officials",
        "minister",
        "spokesman",
        "spokeswoman",
        "member",
        "members",
        "player",
        "players",
        "star",
        "stars",
        "both",
    }
)

_LEADING_ROLE_TITLES = _HONORIFICS | frozenset(
    {
        "chancellor",
        "prime",
        "minister",
        "secretary",
        "chairman",
        "chairwoman",
        "ceo",
        "director",
        "coach",
        "judge",
        "justice",
        "general",
        "colonel",
        "captain",
        "officer",
        "ambassador",
        "premier",
        "mayor",
        "king",
        "queen",
        "prince",
        "princess",
    }
)


def is_pronoun_surface(text: str) -> bool:
    """Return True if ``text`` is a standalone pronoun surface form."""
    cleaned = text.strip().lower().rstrip(".")
    return cleaned in _PRONOUNS


def is_generic_or_descriptive_surface(text: str) -> bool:
    """Return True if ``text`` is a generic/descriptive NP unsuitable for cross-doc aliases or blocking keys."""
    stripped = text.strip()
    if not stripped or is_pronoun_surface(stripped):
        return True
    if _POSSESSIVE_RE.search(stripped):
        return True

    raw_tokens = stripped.split()
    alpha_tokens = [re.sub(r"[^A-Za-z0-9]+", "", tok) for tok in raw_tokens]
    alpha_tokens = [tok for tok in alpha_tokens if tok]
    if not alpha_tokens:
        return True

    if not any(ch.isupper() for ch in stripped):
        return True

    first_lower = alpha_tokens[0].lower()
    if first_lower in _NON_PROPER_LEADING_WORDS:
        return True

    last_tok = alpha_tokens[-1]
    if len(alpha_tokens) == 1:
        return first_lower in _GENERIC_NOUNS

    if first_lower == "the":
        rest = alpha_tokens[1:]
        if len(rest) == 1 and rest[0].lower() in _GENERIC_NOUNS:
            return True

    # Multi-word phrases whose head (final) token has no uppercase letters (e.g. "The Tory leader",
    # "UK government", "GTA games") are descriptive common-noun phrases, not proper names.
    if not any(ch.isupper() for ch in last_tok):
        return True

    return False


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


def _has_leading_title(name: str) -> bool:
    tokens = [re.sub(r"[^A-Za-z]+", "", tok).lower() for tok in name.split()]
    tokens = [tok for tok in tokens if tok]
    return bool(tokens) and tokens[0] in _LEADING_ROLE_TITLES


def select_canonical_name(
    names: Iterable[str],
    *,
    counts: Mapping[str, int] | None = None,
) -> str:
    """Select the preferred canonical display name from a collection of surface forms.

    Uses per-alias occurrence ``counts`` (when provided) together with proper-name quality:
    prefers frequent clean proper names over descriptive NPs, possessives, titled forms, or
    bare surnames, while keeping high-frequency acronyms (e.g. ``BBC``, ``UK``) competitive.
    """
    cleaned = [n.strip() for n in names if n and n.strip() and not is_pronoun_surface(n)]
    if not cleaned:
        fallback = [n.strip() for n in names if n and n.strip()]
        return fallback[0] if fallback else ""

    raw_freq = Counter(cleaned)
    unique = list(dict.fromkeys(cleaned))

    def _effective_freq(name: str) -> int:
        if counts is not None and name in counts:
            return max(int(counts[name]), 1)
        return max(raw_freq[name], 1)

    def _rank(name: str) -> tuple[int, float, int, int, int, str]:
        norm_tokens = normalize_surface_form(name).split()
        raw_tokens = name.split()
        generic = is_generic_or_descriptive_surface(name)
        overly_long = len(raw_tokens) > 5
        clean_tier = 0 if (not generic and not overly_long) else 1

        acronym_like = _is_acronym_like(name)
        has_title = _has_leading_title(name)
        is_multi_word = len(norm_tokens) >= 2 and not acronym_like

        weight = float(_effective_freq(name))
        if is_multi_word:
            weight *= 2.0
        if has_title:
            weight *= 0.6
        if acronym_like:
            weight *= 0.5

        return (
            clean_tier,
            -weight,
            1 if has_title else 0,
            1 if acronym_like else 0,
            len(raw_tokens),
            name,
        )

    return min(unique, key=_rank)
