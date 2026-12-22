"""Cross-document entity scoring and incremental resolution engine."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Callable, Sequence
from difflib import SequenceMatcher

from lang3s.nlp.ontology.core import Ontology
from lang3s.nlp.pipeline.coref.person_names import PERSON_HONORIFICS

from ._blocking import (
    extract_acronym,
    generate_blocking_keys_for_aliases,
    normalize_surface_form,
    select_canonical_name,
)
from ._models import DocEntityProfile, KBCandidate, KBMentionLink, KBResolutionResult

CandidateLookup = Callable[[Sequence[str], Sequence[float]], Sequence[KBCandidate]]

_PERSON_TITLES = PERSON_HONORIFICS | frozenset(
    {
        "president",
        "vice",
        "senator",
        "sen",
        "governor",
        "gov",
        "mayor",
        "judge",
        "justice",
        "general",
        "gen",
        "colonel",
        "captain",
        "officer",
        "coach",
        "king",
        "queen",
        "prince",
        "princess",
        "lord",
        "lady",
        "chairman",
        "chairwoman",
        "ceo",
        "director",
        "minister",
        "secretary",
        "ambassador",
        "chancellor",
        "premier",
        "rep",
        "representative",
        "lt",
        "sgt",
        "father",
        "sister",
        "brother",
    }
)
_PERSON_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv"})


def _person_name_tokens(name: str) -> tuple[str, ...]:
    tokens: list[str] = []
    for raw in name.split():
        cleaned = re.sub(r"\W+", "", raw).lower()
        if cleaned and cleaned not in _PERSON_TITLES:
            tokens.append(cleaned)
    while len(tokens) > 1 and tokens[-1] in _PERSON_SUFFIXES:
        tokens.pop()
    return tuple(tokens)


def _given_token_compatible(tok_a: str, tok_b: str) -> bool:
    if tok_a == tok_b:
        return True
    if len(tok_a) == 1 and tok_b.startswith(tok_a):
        return True
    if len(tok_b) == 1 and tok_a.startswith(tok_b):
        return True
    return False


def _multi_token_person_pair_compatible(tokens_a: tuple[str, ...], tokens_b: tuple[str, ...]) -> bool:
    surname_a = tokens_a[-1]
    surname_b = tokens_b[-1]
    if surname_a == surname_b:
        if not _given_token_compatible(tokens_a[0], tokens_b[0]):
            return False
        mid_a = tokens_a[1:-1]
        mid_b = tokens_b[1:-1]
        if mid_a and mid_b:
            for ma, mb in zip(mid_a, mid_b):
                if not _given_token_compatible(ma, mb):
                    return False
        return True
    return bool(set(tokens_a).intersection(tokens_b))


def _is_person_pair(profile: DocEntityProfile, candidate: KBCandidate) -> bool:
    return Ontology.is_ontology_type(profile.ontology_path, "person") and Ontology.is_ontology_type(
        candidate.ontology_path, "person"
    )


def _person_sieve_veto(profile: DocEntityProfile, candidate: KBCandidate) -> bool:
    if not _is_person_pair(profile, candidate):
        return False
    p_multi = [t for n in (profile.canonical_name, *profile.aliases) if len(t := _person_name_tokens(n)) >= 2]
    c_multi = [t for n in (candidate.canonical_name, *candidate.aliases) if len(t := _person_name_tokens(n)) >= 2]
    if not p_multi or not c_multi:
        return False

    # Hard veto: zero overlapping name tokens across all multi-token person names.
    p_all_words = {w for t in p_multi for w in t}
    c_all_words = {w for t in c_multi for w in t}
    if p_all_words.isdisjoint(c_all_words):
        return True

    # Hard veto: no compatible multi-token name pair (e.g., same surname + different given name or middle initial).
    return not any(_multi_token_person_pair_compatible(pa, cb) for pa in p_multi for cb in c_multi)


def _genders_clash(genders_a: Sequence[str], genders_b: Sequence[str]) -> bool:
    set_a = set(genders_a)
    set_b = set(genders_b)
    return bool(set_a and set_b and set_a.isdisjoint(set_b))


def _merge_genders(existing: Sequence[str], incoming: Sequence[str]) -> list[str]:
    set_a = set(existing)
    set_b = set(incoming)
    if not set_a:
        return sorted(set_b)
    if not set_b:
        return sorted(set_a)
    overlap = set_a & set_b
    return sorted(overlap if overlap else set_a)


def _l2_norm(vec: Sequence[float]) -> float:
    return math.sqrt(sum(v * v for v in vec))


def _normalize(vec: Sequence[float]) -> list[float]:
    norm = _l2_norm(vec)
    if norm <= 0.0:
        return [0.0 for _ in vec]
    return [v / norm for v in vec]


def _cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float | None:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return None
    norm_a = _l2_norm(vec_a)
    norm_b = _l2_norm(vec_b)
    if norm_a <= 0.0 or norm_b <= 0.0:
        return None
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    return dot / (norm_a * norm_b)


def _pair_lexical_similarity(name_a: str, name_b: str) -> float:
    norm_a = normalize_surface_form(name_a)
    norm_b = normalize_surface_form(name_b)
    if not norm_a or not norm_b:
        return 0.0
    if norm_a == norm_b:
        return 1.0

    # Acronym match (e.g. "un" vs "united nations")
    acro_a = extract_acronym(norm_a)
    acro_b = extract_acronym(norm_b)
    if (acro_a is not None and acro_a == norm_b) or (acro_b is not None and acro_b == norm_a):
        return 0.9

    # Surname / head-token or token-subset match (e.g. "obama" vs "barack obama")
    tokens_a = norm_a.split()
    tokens_b = norm_b.split()
    set_a = set(tokens_a)
    set_b = set(tokens_b)
    if set_a < set_b or set_b < set_a:
        return 0.85

    return SequenceMatcher(None, norm_a, norm_b).ratio()


def _max_lexical_similarity(profile: DocEntityProfile, candidate: KBCandidate) -> float:
    profile_names = [profile.canonical_name, *profile.aliases]
    candidate_names = [candidate.canonical_name, *candidate.aliases]

    # When both Person clusters already have multi-token full names, compare full names against full names
    # so bare-surname aliases (e.g. "Smith") cannot inflate similarity to 1.0.
    if _is_person_pair(profile, candidate):
        p_full = [n for n in profile_names if len(_person_name_tokens(n)) >= 2]
        c_full = [n for n in candidate_names if len(_person_name_tokens(n)) >= 2]
        if p_full and c_full:
            profile_names = p_full
            candidate_names = c_full

    best = 0.0
    for p_name in profile_names:
        for c_name in candidate_names:
            score = _pair_lexical_similarity(p_name, c_name)
            if score > best:
                best = score
                if best >= 1.0:
                    return 1.0
    return best


def _select_majority_ontology_path(type_counts: dict[str, int], fallback: str) -> str:
    if not type_counts:
        return fallback
    return min(
        type_counts.keys(),
        key=lambda path: (-type_counts[path], -len(path.split(".")), path),
    )


def _update_weighted_embedding(
    existing_embedding: Sequence[float],
    cluster_count: int,
    new_embedding: Sequence[float],
) -> list[float]:
    has_existing = bool(existing_embedding) and _l2_norm(existing_embedding) > 0.0
    has_new = bool(new_embedding) and _l2_norm(new_embedding) > 0.0

    if not has_new:
        return list(existing_embedding)
    if not has_existing or len(existing_embedding) != len(new_embedding):
        return _normalize(new_embedding)

    weight = max(cluster_count, 1)
    total = weight + 1
    combined = [(old * weight + new) / total for old, new in zip(existing_embedding, new_embedding)]
    return _normalize(combined)


def _merge_profile_into_candidate(candidate: KBCandidate, profile: DocEntityProfile) -> None:
    type_counts = dict(candidate.type_counts)
    if not type_counts and candidate.ontology_path:
        type_counts[candidate.ontology_path] = max(candidate.cluster_count, 1)
    type_counts[profile.ontology_path] = type_counts.get(profile.ontology_path, 0) + 1
    candidate.type_counts = type_counts
    candidate.ontology_path = _select_majority_ontology_path(type_counts, candidate.ontology_path)

    candidate.embedding = _update_weighted_embedding(
        candidate.embedding,
        candidate.cluster_count,
        profile.embedding,
    )
    candidate.cluster_count += 1
    candidate.mention_count += len(profile.mention_ids)

    seen_aliases = set(candidate.aliases)
    merged_counts = dict(candidate.alias_counts)
    if not merged_counts:
        for existing_alias in candidate.aliases:
            merged_counts[existing_alias] = 1
    incoming_counts = profile.alias_counts or {
        a.strip(): 1 for a in [profile.canonical_name, *profile.aliases] if a.strip()
    }
    for alias, count in incoming_counts.items():
        cleaned = alias.strip()
        if cleaned:
            merged_counts[cleaned] = merged_counts.get(cleaned, 0) + max(int(count), 1)
    for alias in [profile.canonical_name, *profile.aliases]:
        cleaned = alias.strip()
        if cleaned and cleaned not in seen_aliases:
            seen_aliases.add(cleaned)
            candidate.aliases.append(cleaned)

    candidate.alias_counts = merged_counts
    candidate.canonical_name = select_canonical_name(
        [candidate.canonical_name, *candidate.aliases],
        counts=merged_counts,
    )
    candidate.blocking_keys = generate_blocking_keys_for_aliases([candidate.canonical_name, *candidate.aliases])
    candidate.genders = _merge_genders(candidate.genders, profile.genders)


class CrossDocResolver:
    """Incremental cross-document coreference resolver.

    Scores ``(DocEntityProfile, KBCandidate)`` pairs using lexical name/alias similarity,
    ontology compatibility, and embedding cosine similarity, while strictly rejecting
    ontology-incompatible pairs.
    """

    def __init__(
        self,
        ontology: Ontology,
        *,
        threshold: float = 0.72,
        lexical_weight: float = 0.45,
        ontology_weight: float = 0.15,
        embedding_weight: float = 0.40,
        in_batch_embedding_threshold: float = 0.5,
    ) -> None:
        self.ontology = ontology
        self.threshold = threshold
        self.lexical_weight = lexical_weight
        self.ontology_weight = ontology_weight
        self.embedding_weight = embedding_weight
        self.in_batch_embedding_threshold = in_batch_embedding_threshold

    def score_pair(self, profile: DocEntityProfile, candidate: KBCandidate) -> float:
        """Score compatibility between a document profile and a KB candidate in ``[0.0, 1.0]``.

        Strictly returns ``0.0`` when ``Ontology.is_compatible`` is ``False``.
        """
        if not self.ontology.is_compatible(profile.ontology_path, candidate.ontology_path):
            return 0.0
        if _genders_clash(profile.genders, candidate.genders):
            return 0.0
        if _person_sieve_veto(profile, candidate):
            return 0.0

        lexical = _max_lexical_similarity(profile, candidate)
        ont_score = self.ontology.compatibility_score(profile.ontology_path, candidate.ontology_path)
        cos_sim = _cosine_similarity(profile.embedding, candidate.embedding)

        if cos_sim is None:
            non_emb_weight = self.lexical_weight + self.ontology_weight
            if non_emb_weight <= 0.0:
                return 0.0
            return (self.lexical_weight * lexical + self.ontology_weight * ont_score) / non_emb_weight

        clamped_cos = max(0.0, min(1.0, cos_sim))
        total_weight = self.lexical_weight + self.ontology_weight + self.embedding_weight
        if total_weight <= 0.0:
            return 0.0
        return (
            self.lexical_weight * lexical
            + self.ontology_weight * ont_score
            + self.embedding_weight * clamped_cos
        ) / total_weight

    def resolve(
        self,
        profiles: Sequence[DocEntityProfile],
        lookup: CandidateLookup,
    ) -> KBResolutionResult:
        """Resolve a batch of document entity profiles incrementally against existing and newly created KB entities.

        Args:
            profiles: Document entity profiles to resolve.
            lookup: Callback accepting ``(blocking_keys, embedding)`` and returning candidate KB entities.

        Returns:
            ``KBResolutionResult`` containing newly created entities, updated existing entities, and mention links.
        """
        created_by_id: dict[str, KBCandidate] = {}
        created_order: list[str] = []
        updated_by_id: dict[int | str, KBCandidate] = {}
        updated_order: list[int | str] = []
        in_batch_blocks: dict[str, list[str]] = defaultdict(list)
        links: list[KBMentionLink] = []

        for profile in profiles:
            profile_aliases = [profile.canonical_name, *profile.aliases]
            blocking_keys = generate_blocking_keys_for_aliases(profile_aliases)

            candidates_by_id: dict[int | str, KBCandidate] = {}
            for ext in lookup(blocking_keys, profile.embedding):
                if ext.id in updated_by_id:
                    candidates_by_id[ext.id] = updated_by_id[ext.id]
                elif ext.id in created_by_id:
                    candidates_by_id[ext.id] = created_by_id[ext.id]
                else:
                    candidates_by_id[ext.id] = ext

            # Gather in-batch newly created KB entities via blocking keys and embedding similarity.
            for key in blocking_keys:
                for cid in in_batch_blocks.get(key, ()):
                    candidates_by_id[cid] = created_by_id[cid]

            if profile.embedding and _l2_norm(profile.embedding) > 0.0:
                for cid, created_entity in created_by_id.items():
                    if cid in candidates_by_id:
                        continue
                    sim = _cosine_similarity(profile.embedding, created_entity.embedding)
                    if sim is not None and sim >= self.in_batch_embedding_threshold:
                        candidates_by_id[cid] = created_entity

            best_candidate: KBCandidate | None = None
            best_score = -1.0
            for cand in candidates_by_id.values():
                score = self.score_pair(profile, cand)
                if score < self.threshold:
                    continue
                if score > best_score or (
                    score == best_score
                    and best_candidate is not None
                    and str(cand.id) < str(best_candidate.id)
                ):
                    best_score = score
                    best_candidate = cand

            if best_candidate is not None:
                if best_candidate.id in created_by_id:
                    target = created_by_id[str(best_candidate.id)]
                    _merge_profile_into_candidate(target, profile)
                    for key in target.blocking_keys:
                        if str(target.id) not in in_batch_blocks[key]:
                            in_batch_blocks[key].append(str(target.id))
                else:
                    if best_candidate.id not in updated_by_id:
                        updated_by_id[best_candidate.id] = best_candidate.model_copy(deep=True)
                        updated_order.append(best_candidate.id)
                    target = updated_by_id[best_candidate.id]
                    _merge_profile_into_candidate(target, profile)

                for mention_id in profile.mention_ids:
                    links.append(
                        KBMentionLink(
                            annotation_id=mention_id,
                            document_id=profile.document_id,
                            kb_entity_id=target.id,
                            confidence=best_score,
                        )
                    )
            else:
                new_id = f"new:{len(created_order)}"
                initial_aliases = list(dict.fromkeys(a.strip() for a in profile_aliases if a.strip()))
                initial_counts = (
                    {k.strip(): max(int(v), 1) for k, v in profile.alias_counts.items() if k.strip()}
                    if profile.alias_counts
                    else {a: 1 for a in initial_aliases}
                )
                canonical = (
                    select_canonical_name(initial_aliases, counts=initial_counts)
                    if initial_aliases
                    else profile.canonical_name
                )
                new_keys = generate_blocking_keys_for_aliases([canonical, *initial_aliases])
                entity = KBCandidate(
                    id=new_id,
                    canonical_name=canonical,
                    ontology_path=profile.ontology_path,
                    aliases=initial_aliases,
                    alias_counts=initial_counts,
                    type_counts={profile.ontology_path: 1},
                    embedding=list(profile.embedding),
                    cluster_count=1,
                    mention_count=len(profile.mention_ids),
                    blocking_keys=new_keys,
                    genders=sorted(set(profile.genders)),
                )
                created_by_id[new_id] = entity
                created_order.append(new_id)
                for key in new_keys:
                    in_batch_blocks[key].append(new_id)

                for mention_id in profile.mention_ids:
                    links.append(
                        KBMentionLink(
                            annotation_id=mention_id,
                            document_id=profile.document_id,
                            kb_entity_id=new_id,
                            confidence=1.0,
                        )
                    )

        return KBResolutionResult(
            created=[created_by_id[cid] for cid in created_order],
            updated=[updated_by_id[uid] for uid in updated_order],
            links=links,
        )
