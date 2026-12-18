"""Neural semantic pass for the multi-pass sieve coreference resolver.

``neural_semantic_pass`` links lexically dissimilar nominal aliases (``Apple`` and ``the tech giant``) that the
deterministic sieves leave apart. Each non-pronoun mention whose cluster is still a singleton is an anaphor. Its
candidates are the clusters of the earlier non-pronoun mentions in its antecedent window. A candidate cluster is scored
with cluster-enriched features: the ``create_coref_mention`` features of its canonical mention, the mean embedding of
its non-pronoun members, and the cluster's gender and NER filling unknown indices. The anaphor joins the best-scoring
candidate only when that score beats the ranker's dummy (no antecedent) score. Candidates whose clusters clash with the
anaphor (``CorefState.can_merge``) are never scored, and the pass only merges singletons, so it never breaks a link an
earlier pass made.
"""

from __future__ import annotations

from typing import Any

import torch

from lang3s.nlp.schema import Document, TextAnnotation

from ._coref_ranker import GENDER_ANIMACY_MAP, FastCorefRanker, create_coref_mention
from ._sieve_mentions import SieveMention
from ._sieve_state import CorefState, MentionCluster

__all__ = ["neural_semantic_pass"]

# Feature keys ``FastCorefRanker.batch_predict`` reads besides ``emb``
FEATURE_KEYS = ("pos_idx", "ner_idx", "gender_idx")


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
    """Canonical-mention features with the members' mean embedding and cluster-level gender and NER indices."""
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
    """Root of each compatible candidate cluster in the window, mapped to its mention distance from ``anaphor``."""
    distances: dict[int, int] = {}
    own = state.find(anaphor.index)
    for j in range(anaphor.index - 1, max(0, anaphor.index - max_antecedents) - 1, -1):
        mention = state.mentions[j]
        root = state.find(j)
        if mention.is_pronoun or root == own or root in distances:
            continue
        if state.can_merge(anaphor.index, j):
            distances[root] = anaphor.index - j
    return distances


def _batch(rows: list[dict[str, Any]], device: str | torch.device) -> dict[str, torch.Tensor]:
    return {
        "emb": torch.stack([r["emb"] for r in rows]).to(device=device, dtype=torch.float32),
        **{key: torch.tensor([r[key] for r in rows], device=device) for key in FEATURE_KEYS},
    }


def neural_semantic_pass(
    state: CorefState, document: Document, ranker: FastCorefRanker, *, max_antecedents: int = 50
) -> None:
    """Merge each singleton non-pronoun mention into the candidate cluster the ranker scores above its dummy score.

    Args:
        state: The shared cluster state; only merged, never split.
        document: The document the mentions come from.
        ranker: The neural pairwise ranker scoring anaphor-candidate pairs.
        max_antecedents: How many preceding mentions the antecedent window spans.
    """
    if document.text is None:
        return
    features = _Features()
    device = ranker.device
    max_bin = ranker.max_distance_bins - 1
    for anaphor in state.mentions:
        if anaphor.is_pronoun or len(state.cluster_of(anaphor.index).mentions) > 1:
            continue
        candidates = _candidates(state, anaphor, max_antecedents)
        if not candidates:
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
        distances = torch.tensor([min(candidates[r], max_bin) for r in roots], device=device)
        with torch.inference_mode():
            anaphors = _batch([anaphor_features] * len(rows), device)
            scores = ranker.batch_predict(anaphors, _batch(rows, device), distances)
            dummy = float(ranker.dummy_score)
        best = int(torch.argmax(scores))
        if float(scores[best]) > dummy:
            state.merge(roots[best], anaphor.index)
