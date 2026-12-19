"""Neural semantic pass for the multi-pass sieve coreference resolver.

``neural_semantic_pass`` links lexically dissimilar nominal aliases (``Apple`` and ``the tech giant``) that the
deterministic sieves leave apart. It scores exactly the examples ``iter_anaphor_examples`` builds (the same builder
the ``FastCorefRanker`` trainer uses): each singleton non-pronoun anaphor against its compatible candidate clusters,
with cluster-enriched features and distance buckets capped at the ranker's ``max_distance_bins``. The anaphor joins the
best-scoring candidate only when that score beats the anaphor's own no-antecedent score
(``ranker.no_antecedent_scores`` of its rows: a per-anaphor score for a version-2 ranker, the constant ``dummy_score``
for a legacy version-1 ranker). Because the builder reads
the live state, a merge shapes the later examples. Candidates whose clusters clash with the anaphor
(``CorefState.can_merge``) are never scored, and the pass only merges singletons, so it never breaks a link an earlier
pass made.
"""

from __future__ import annotations

import torch

from lang3s.nlp.schema import Document

from ._coref_ranker import FastCorefRanker
from ._neural_examples import batch_anaphor_examples, iter_anaphor_examples
from ._sieve_state import CorefState

__all__ = ["neural_semantic_pass"]


def neural_semantic_pass(
    state: CorefState, document: Document, ranker: FastCorefRanker, *, max_antecedents: int = 50
) -> None:
    """Merge each singleton non-pronoun mention into the candidate cluster scored above its own no-antecedent score.

    Args:
        state: The shared cluster state; only merged, never split.
        document: The document the mentions come from.
        ranker: The neural pairwise ranker scoring anaphor-candidate pairs (one ``batch_predict`` and one
            ``no_antecedent_scores`` call per anaphor).
        max_antecedents: How many preceding mentions the antecedent window spans.
    """
    if document.text is None:
        return
    device = ranker.device
    examples = iter_anaphor_examples(state, max_antecedents=max_antecedents, max_distance_bins=ranker.max_distance_bins)
    for example in examples:
        pairs = batch_anaphor_examples([example])
        with torch.inference_mode():
            anaphors = {key: tensor.to(device) for key, tensor in pairs.mention_batch.items()}
            candidates = {key: tensor.to(device) for key, tensor in pairs.candidate_batch.items()}
            scores = ranker.batch_predict(anaphors, candidates, pairs.distances.to(device))
            no_antecedent = float(ranker.no_antecedent_scores(anaphors)[0])
        best = int(torch.argmax(scores))
        if float(scores[best]) > no_antecedent:
            state.merge(example.roots[best], example.anaphor.index)
