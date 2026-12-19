"""The examples the hybrid neural semantic pass scores, shared with the ``FastCorefRanker`` trainer.

``iter_anaphor_examples`` is a lazy generator over a live ``CorefState``. An anaphor is a non-pronoun mention whose
cluster is still a singleton when the generator reaches it. Its candidates are the clusters of the earlier non-pronoun
mentions in its window of ``max_antecedents`` preceding mention positions, one per cluster root and ordered by root,
excluding clusters that clash with it (``CorefState.can_merge``). An anaphor that the head-match sieves'
``ambiguous_surname`` rule finds ambiguous (``Coach Smith`` after ``John Smith`` and ``Mary Smith``) is skipped, so
the neural pass never scores or merges it and the trainer never trains on it. A candidate cluster is described by
cluster-enriched features: the ``create_coref_mention`` features of its canonical mention (including the canonical
mention's ``head_emb``), the mean embedding of its non-pronoun members, and the cluster's gender and NER filling
unknown indices. Its distance bucket is the number of non-pronoun mentions strictly between the anaphor and the
cluster's nearest preceding non-pronoun member, capped at the last bin.

``batch_anaphor_examples`` flattens examples into the ``CandidatePairs`` tensors ``FastCorefRanker.batch_predict`` and
``FastCorefRanker.no_antecedent_scores`` read (``emb`` and ``head_emb`` as float32 rows, ``pos_idx``, ``ner_idx``,
``gender_idx``, ``det_idx`` and ``number_idx`` as long indices), and ``run_sieve_stage`` runs the speaker pass and the
deterministic sieves (the pipeline's ``sieve`` stage), so the neural pass at inference and the trainer see the same
state and score the same tensors.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

import torch

from lang3s.nlp.schema import Document, TextAnnotation

from .ranker import GENDER_ANIMACY_MAP, RANKER_FEATURE_KEYS, CandidatePairs, create_coref_mention
from .sieve_head_match import ambiguous_surname, proper_head_noun_match, relaxed_head_match, strict_head_match
from .sieve_mentions import SieveMention
from .sieve_passes import exact_string_match, relaxed_exact_string_match
from .sieve_precise import (
    acronym_match,
    appositive_match,
    demonym_match,
    predicate_nominative_match,
    role_appositive_match,
)
from .sieve_pronouns import speaker_discourse_pass
from .sieve_state import CorefState, MentionCluster

__all__ = ["AnaphorExample", "batch_anaphor_examples", "iter_anaphor_examples", "run_sieve_stage"]

# Index feature keys ``FastCorefRanker.batch_predict`` reads (besides the ``emb`` and ``head_emb`` embeddings)
FEATURE_KEYS = (*RANKER_FEATURE_KEYS, "det_idx", "number_idx")


@dataclass(frozen=True)
class AnaphorExample:
    """One anaphor and its candidate clusters, as the neural semantic pass scores them.

    Attributes:
        anaphor: The singleton non-pronoun mention looking for an antecedent.
        roots: The root mention position of each candidate cluster, ascending.
        anaphor_features: The anaphor's ``create_coref_mention`` features.
        candidate_features: The cluster-enriched features of each candidate, aligned with ``roots``.
        distances: The capped distance bucket of each candidate, aligned with ``roots``.
    """

    anaphor: SieveMention
    roots: list[int]
    anaphor_features: dict[str, Any]
    candidate_features: list[dict[str, Any]]
    distances: list[int]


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


class _Features:
    """Lazily computed ``create_coref_mention`` features per mention position."""

    def __init__(self) -> None:
        self._cache: dict[int, dict[str, Any] | None] = {}

    def of(self, mention: SieveMention) -> dict[str, Any] | None:
        if mention.index not in self._cache:
            annotation = _annotation(mention)
            self._cache[mention.index] = None if annotation is None else create_coref_mention(annotation)
        return self._cache[mention.index]


def _annotation(mention: SieveMention) -> TextAnnotation | None:
    """The annotation behind ``mention``; a speech participant without one is represented by its head token."""
    if mention.annotation is not None:
        return mention.annotation
    if mention.head is not None and mention.end - mention.start == 1:
        return mention.head
    return None


def _cluster_features(cluster: MentionCluster, features: _Features) -> dict[str, Any] | None:
    """Canonical-mention features (and head embedding) with the members' mean embedding and cluster-level gender and NER
    indices."""
    members = [(m, f) for m in cluster.mentions if not m.is_pronoun and (f := features.of(m)) is not None]
    if not members:
        return None
    canonical = cluster.canonical
    base = next((f for m, f in members if m is canonical), members[0][1])
    enriched = dict(base)
    enriched["emb"] = torch.stack([f["emb"] for _, f in members]).mean(dim=0)
    if enriched["ner_idx"] == 0:
        enriched["ner_idx"] = next((f["ner_idx"] for _, f in members if f["ner_idx"]), 0)
    if enriched["gender_idx"] == 0:
        if len(cluster.genders) == 1:
            enriched["gender_idx"] = GENDER_ANIMACY_MAP.get(next(iter(cluster.genders)), 0)
        if enriched["gender_idx"] == 0:
            enriched["gender_idx"] = next((f["gender_idx"] for _, f in members if f["gender_idx"]), 0)
    return enriched


def _candidates(state: CorefState, anaphor: SieveMention, max_antecedents: int) -> dict[int, int]:
    """Root of each compatible candidate cluster in the window, mapped to its uncapped distance bucket.

    The bucket counts the non-pronoun mentions strictly between ``anaphor`` and the cluster's nearest preceding
    non-pronoun member, which is the first member met when scanning the window backwards.
    """
    buckets: dict[int, int] = {}
    seen: set[int] = set()
    own = state.find(anaphor.index)
    between = 0
    for j in range(anaphor.index - 1, max(0, anaphor.index - max_antecedents) - 1, -1):
        mention = state.mentions[j]
        if mention.is_pronoun:
            continue
        root = state.find(j)
        if root != own and root not in seen:
            seen.add(root)
            if state.can_merge(anaphor.index, j):
                buckets[root] = between
        between += 1
    return buckets


def iter_anaphor_examples(
    state: CorefState, *, max_antecedents: int = 50, max_distance_bins: int = 10
) -> Iterator[AnaphorExample]:
    """Yield each anaphor's example, reading ``state`` as it is when the anaphor is reached.

    Merges a caller makes between yields therefore shape the later examples.

    Args:
        state: The shared cluster state.
        max_antecedents: How many preceding mention positions the antecedent window spans.
        max_distance_bins: Number of distance buckets; larger distances fall in the last one.
    """
    features = _Features()
    max_bin = max_distance_bins - 1
    for anaphor in state.mentions:
        if anaphor.is_pronoun or len(state.cluster_of(anaphor.index).mentions) > 1:
            continue
        candidates = _candidates(state, anaphor, max_antecedents)
        if not candidates or ambiguous_surname(state, anaphor):
            continue
        anaphor_features = features.of(anaphor)
        if anaphor_features is None:
            continue
        roots: list[int] = []
        rows: list[dict[str, Any]] = []
        for root in sorted(candidates):
            row = _cluster_features(state.cluster_of(root), features)
            if row is not None:
                roots.append(root)
                rows.append(row)
        if not rows:
            continue
        yield AnaphorExample(
            anaphor=anaphor,
            roots=roots,
            anaphor_features=anaphor_features,
            candidate_features=rows,
            distances=[min(candidates[root], max_bin) for root in roots],
        )


def _batch(rows: Sequence[dict[str, Any]]) -> dict[str, torch.Tensor]:
    return {
        "emb": torch.stack([torch.as_tensor(r["emb"]) for r in rows]).to(dtype=torch.float32),
        "head_emb": torch.stack([torch.as_tensor(r["head_emb"]) for r in rows]).to(dtype=torch.float32),
        **{key: torch.tensor([int(r[key]) for r in rows], dtype=torch.long) for key in FEATURE_KEYS},
    }


def batch_anaphor_examples(examples: Sequence[AnaphorExample]) -> CandidatePairs:
    """Flatten ``examples`` into CPU candidate pairs; ``routing`` maps each example's position to its pair indices.

    Raises:
        ValueError: If ``examples`` is empty.
    """
    if not examples:
        raise ValueError("At least one anaphor example is required")
    anaphors: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    distances: list[int] = []
    routing: dict[int, list[int]] = {}
    for k, example in enumerate(examples):
        routing[k] = list(range(len(distances), len(distances) + len(example.roots)))
        anaphors.extend([example.anaphor_features] * len(example.roots))
        candidates.extend(example.candidate_features)
        distances.extend(example.distances)
    return CandidatePairs(
        mention_batch=_batch(anaphors),
        candidate_batch=_batch(candidates),
        distances=torch.tensor(distances, dtype=torch.long),
        routing=routing,
    )
