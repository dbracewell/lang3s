"""Story 127 (AC1): the hard-mask score of ``FastCorefRanker`` is a public constant, ``MASK_SCORE``.

The coreference trainer decides whether a mention's gold antecedents are all hard-masked by comparing their scores to
``MASK_SCORE``, so the ranker must fill invalid pairs with exactly that value. Features are hand-built tensors; no
model is downloaded. ``MASK_SCORE`` is imported in each test, so its absence fails the tests here without breaking
collection elsewhere.
"""

from __future__ import annotations

import torch

from lang3s.nlp.pipeline.coref.ranker import FastCorefRanker

DIM = 8
MASC, FEM, NEUT, PLUR = 1, 2, 3, 4


def _batch(gender: list[int]) -> dict[str, torch.Tensor]:
    n = len(gender)
    gen = torch.Generator().manual_seed(len(gender) + sum(gender))
    return {
        "emb": torch.randn(n, DIM, generator=gen),
        "pos_idx": torch.full((n,), 12, dtype=torch.long),
        "ner_idx": torch.full((n,), 1, dtype=torch.long),
        "gender_idx": torch.tensor(gender, dtype=torch.long),
        # Story 130: the default (version 2) ranker also reads the determiner, number and head embedding.
        "det_idx": torch.full((n,), 2, dtype=torch.long),
        "number_idx": torch.full((n,), 1, dtype=torch.long),
        "head_emb": torch.randn(n, DIM, generator=gen),
    }


def _ranker() -> FastCorefRanker:
    torch.manual_seed(0)
    model = FastCorefRanker(embedding_dim=DIM, hidden_dim=16, max_distance_bins=10)
    model.eval()
    return model


def test_mask_score_is_exported_from_the_coref_package():
    import lang3s.nlp.pipeline.coref.ranker as ranker
    from lang3s.nlp.pipeline.coref.ranker import MASK_SCORE

    assert hasattr(ranker, "MASK_SCORE")
    assert MASK_SCORE == -1e4


def test_masc_anaphor_against_neut_candidate_scores_exactly_mask_score():
    from lang3s.nlp.pipeline.coref.ranker import MASK_SCORE

    model = _ranker()
    with torch.inference_mode():
        scores = model.batch_predict(_batch([MASC]), _batch([NEUT]), torch.tensor([1]))

    assert scores.shape == (1,)
    assert float(scores[0]) == MASK_SCORE


def test_every_hard_mask_rule_scores_exactly_mask_score():
    from lang3s.nlp.pipeline.coref.ranker import MASK_SCORE

    anaphors = [MASC, FEM, MASC, FEM, NEUT, NEUT]
    candidates = [FEM, MASC, NEUT, NEUT, MASC, FEM]
    model = _ranker()
    with torch.inference_mode():
        scores = model.batch_predict(_batch(anaphors), _batch(candidates), torch.ones(6, dtype=torch.long))

    assert scores.tolist() == [MASK_SCORE] * 6


def test_unmasked_pairs_score_above_mask_score():
    from lang3s.nlp.pipeline.coref.ranker import MASK_SCORE

    anaphors = [MASC, FEM, NEUT, PLUR, 0, MASC]
    candidates = [MASC, FEM, NEUT, NEUT, NEUT, 0]
    model = _ranker()
    with torch.inference_mode():
        scores = model.batch_predict(_batch(anaphors), _batch(candidates), torch.ones(6, dtype=torch.long))

    assert all(score > MASK_SCORE for score in scores.tolist())


def test_mixed_batch_masks_only_the_invalid_pair():
    from lang3s.nlp.pipeline.coref.ranker import MASK_SCORE

    model = _ranker()
    with torch.inference_mode():
        scores = model.batch_predict(_batch([MASC, MASC]), _batch([NEUT, MASC]), torch.tensor([1, 2]))

    assert float(scores[0]) == MASK_SCORE
    assert float(scores[1]) > MASK_SCORE
