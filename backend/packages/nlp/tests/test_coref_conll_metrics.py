"""Story 115: pure-Python MUC, B3, CEAF-e and CoNLL F1 coreference metrics.

Interface under test (approved design, ``lang3s.nlp.pipeline.coref.eval.conll_metrics``, standard library only; the
``lang3s.nlp.pipeline.coref`` package re-exports nothing):

- ``Score`` - frozen dataclass with float fields ``precision_num``, ``precision_den``, ``recall_num``, ``recall_den``
  (all default ``0.0``); properties ``precision``, ``recall`` and ``f1`` (each ``0.0`` when its denominator is 0, ``f1``
  is ``0.0`` when ``P + R == 0``); ``__add__`` sums the four fields (micro-averaging).
- ``muc(gold, predicted)``, ``b_cubed(gold, predicted)``, ``ceaf_e(gold, predicted)`` -> ``Score``. ``gold`` and
  ``predicted`` are sequences of clusters, each a collection of hashable mention keys. Standard CoNLL-2012 definitions:
  MUC (Vilain et al.) with unmatched mentions as their own partitions, B3 over all mentions (singletons count) and
  CEAF-e with the entity similarity ``phi4 = 2|K & R| / (|K| + |R|)`` and an optimal one-to-one alignment.
- ``kuhn_munkres(weights)`` -> ``list[tuple[int, int]]`` - maximum-weight assignment on a possibly rectangular matrix.
- ``CorefMetrics`` - frozen dataclass with ``muc``, ``b_cubed``, ``ceaf_e`` (default ``Score()``), property
  ``conll_f1`` (mean of the three F1s) and component-wise ``__add__``.
- ``evaluate_partitions(gold, predicted)`` -> ``CorefMetrics`` and ``micro_average(metrics)`` -> ``CorefMetrics``.

Every expected number below is calculated by hand in the comments next to it. Nothing here loads a model or a GPU.
"""

from __future__ import annotations

import dataclasses
import itertools

import pytest

from lang3s.nlp.pipeline.coref.eval.conll_metrics import (
    CorefMetrics,
    Score,
    b_cubed,
    ceaf_e,
    evaluate_partitions,
    kuhn_munkres,
    micro_average,
    muc,
)

# --------------------------------------------------------------------------------------------------------------------
# Reference partitions
# --------------------------------------------------------------------------------------------------------------------

# Pradhan et al. (2014), "Scoring Coreference Partitions of Predicted Mentions: A Reference Implementation":
#   key      K1 = {a, b, c}        K2 = {d, e, f, g}
#   response R1 = {a, b}   R2 = {c, d}   R3 = {f, g, h, i}
PRADHAN_GOLD = [{"a", "b", "c"}, {"d", "e", "f", "g"}]
PRADHAN_PRED = [{"a", "b"}, {"c", "d"}, {"f", "g", "h", "i"}]

# Over-merge (Bagga and Baldwin style): two gold entities merged into one response entity.
#   key      K1 = {1..5}   K2 = {6, 7}   K3 = {8..12}
#   response R1 = {1..5, 8..12}   R2 = {6, 7}
OVERMERGE_GOLD = [(1, 2, 3, 4, 5), (6, 7), (8, 9, 10, 11, 12)]
OVERMERGE_PRED = [(1, 2, 3, 4, 5, 8, 9, 10, 11, 12), (6, 7)]


def _assert_prf(score: Score, precision: float, recall: float, f1: float) -> None:
    assert score.precision == pytest.approx(precision)
    assert score.recall == pytest.approx(recall)
    assert score.f1 == pytest.approx(f1)


# --------------------------------------------------------------------------------------------------------------------
# Score
# --------------------------------------------------------------------------------------------------------------------


def test_score_defaults_to_zero_without_division_errors() -> None:
    score = Score()
    assert (score.precision_num, score.precision_den, score.recall_num, score.recall_den) == (0.0, 0.0, 0.0, 0.0)
    _assert_prf(score, 0.0, 0.0, 0.0)


def test_score_precision_recall_f1_from_fields() -> None:
    # P = 1/2, R = 1/4, F1 = 2 * (1/8) / (3/4) = 1/3
    score = Score(precision_num=1.0, precision_den=2.0, recall_num=1.0, recall_den=4.0)
    _assert_prf(score, 0.5, 0.25, 1 / 3)


def test_score_f1_is_zero_when_precision_and_recall_are_zero() -> None:
    score = Score(precision_num=0.0, precision_den=3.0, recall_num=0.0, recall_den=5.0)
    _assert_prf(score, 0.0, 0.0, 0.0)


def test_score_is_frozen() -> None:
    score = Score()
    with pytest.raises(dataclasses.FrozenInstanceError):
        score.precision_num = 1.0  # type: ignore[misc]


def test_score_addition_sums_numerators_and_denominators() -> None:
    total = Score(1.0, 2.0, 3.0, 4.0) + Score(0.5, 1.0, 1.0, 2.0)
    assert total == Score(precision_num=1.5, precision_den=3.0, recall_num=4.0, recall_den=6.0)
    # Micro P = 1.5 / 3 = 0.5, micro R = 4 / 6 = 2/3
    assert total.precision == pytest.approx(0.5)
    assert total.recall == pytest.approx(2 / 3)


# --------------------------------------------------------------------------------------------------------------------
# MUC
# --------------------------------------------------------------------------------------------------------------------


def test_muc_pradhan_example() -> None:
    # Recall: K1 = {a,b,c} splits into {a,b} (R1), {c} (R2) -> 3 - 2 = 1
    #         K2 = {d,e,f,g} splits into {d} (R2), {e} (missing), {f,g} (R3) -> 4 - 3 = 1
    #         num = 2, den = (3-1) + (4-1) = 5 -> R = 0.4
    # Precision: R1 = {a,b} -> 1 partition -> 2 - 1 = 1
    #            R2 = {c,d} -> {c} K1, {d} K2 -> 2 - 2 = 0
    #            R3 = {f,g,h,i} -> {f,g} K2, {h}, {i} missing -> 4 - 3 = 1
    #            num = 2, den = 1 + 1 + 3 = 5 -> P = 0.4
    score = muc(PRADHAN_GOLD, PRADHAN_PRED)
    assert score == Score(precision_num=2.0, precision_den=5.0, recall_num=2.0, recall_den=5.0)
    _assert_prf(score, 0.4, 0.4, 0.4)


def test_muc_overmerge_example() -> None:
    # Recall: every key lies inside one response -> (5-1) + (2-1) + (5-1) = 9 of 9 -> R = 1
    # Precision: R1 (10 mentions) splits into K1 and K3 -> 10 - 2 = 8; R2 -> 2 - 1 = 1; num 9, den 9 + 1 = 10 -> P = 0.9
    # F1 = 2 * 0.9 / 1.9 = 18/19
    score = muc(OVERMERGE_GOLD, OVERMERGE_PRED)
    assert score == Score(precision_num=9.0, precision_den=10.0, recall_num=9.0, recall_den=9.0)
    _assert_prf(score, 0.9, 1.0, 18 / 19)


def test_muc_ignores_singletons() -> None:
    # Adding singleton clusters to both sides changes neither numerators nor denominators.
    gold = [*PRADHAN_GOLD, {"x"}]
    pred = [*PRADHAN_PRED, {"y"}]
    assert muc(gold, pred) == muc(PRADHAN_GOLD, PRADHAN_PRED)


# --------------------------------------------------------------------------------------------------------------------
# B3
# --------------------------------------------------------------------------------------------------------------------


def test_b_cubed_pradhan_example() -> None:
    # Recall: K1: |K1&R1|^2/3 + |K1&R2|^2/3 = 4/3 + 1/3 = 5/3
    #         K2: |K2&R2|^2/4 + |K2&R3|^2/4 = 1/4 + 4/4 = 5/4
    #         num = 5/3 + 5/4 = 35/12, den = 7 gold mentions -> R = 5/12
    # Precision: R1: 4/2 = 2; R2: 1/2 + 1/2 = 1; R3: 4/4 = 1 -> num = 4, den = 8 -> P = 0.5
    # F1 = 2 * 0.5 * 5/12 / (0.5 + 5/12) = (5/12) / (11/12) = 5/11
    score = b_cubed(PRADHAN_GOLD, PRADHAN_PRED)
    assert score.recall_num == pytest.approx(35 / 12)
    assert score.recall_den == pytest.approx(7.0)
    assert score.precision_num == pytest.approx(4.0)
    assert score.precision_den == pytest.approx(8.0)
    _assert_prf(score, 0.5, 5 / 12, 5 / 11)


def test_b_cubed_overmerge_example() -> None:
    # Recall: 25/5 + 4/2 + 25/5 = 12 of 12 -> R = 1
    # Precision: R1: (25 + 25)/10 = 5; R2: 4/2 = 2 -> num 7, den 12 -> P = 7/12
    # F1 = 2 * (7/12) / (19/12) = 14/19
    score = b_cubed(OVERMERGE_GOLD, OVERMERGE_PRED)
    assert score.recall_num == pytest.approx(12.0)
    assert score.recall_den == pytest.approx(12.0)
    assert score.precision_num == pytest.approx(7.0)
    assert score.precision_den == pytest.approx(12.0)
    _assert_prf(score, 7 / 12, 1.0, 14 / 19)


# --------------------------------------------------------------------------------------------------------------------
# CEAF-e
# --------------------------------------------------------------------------------------------------------------------


def test_ceaf_e_pradhan_example() -> None:
    # phi4:      R1          R2          R3
    #   K1   2*2/5 = 0.8  2*1/5 = 0.4    0
    #   K2       0        2*1/6 = 1/3  2*2/8 = 0.5
    # Best alignment K1-R1 + K2-R3 = 1.3 -> R = 1.3 / 2 = 0.65, P = 1.3 / 3 = 13/30, F1 = 0.52
    score = ceaf_e(PRADHAN_GOLD, PRADHAN_PRED)
    assert score.recall_num == pytest.approx(1.3)
    assert score.precision_num == pytest.approx(1.3)
    assert score.recall_den == pytest.approx(2.0)
    assert score.precision_den == pytest.approx(3.0)
    _assert_prf(score, 13 / 30, 0.65, 0.52)


def test_ceaf_e_overmerge_example() -> None:
    # phi4(K1,R1) = 2*5/15 = 2/3, phi4(K3,R1) = 2/3, phi4(K2,R2) = 1 -> best 1 + 2/3 = 5/3
    # R = (5/3)/3 = 5/9, P = (5/3)/2 = 5/6, F1 = 2 * (25/54) / (25/18) = 2/3
    score = ceaf_e(OVERMERGE_GOLD, OVERMERGE_PRED)
    assert score.recall_num == pytest.approx(5 / 3)
    _assert_prf(score, 5 / 6, 5 / 9, 2 / 3)


def test_ceaf_e_uses_optimal_not_greedy_alignment() -> None:
    # key K1 = {a,b,c}, K2 = {d}; response R1 = {a,b,d}, R2 = {c}
    # phi4:   R1                 R2
    #   K1  2*2/6 = 2/3     2*1/4 = 0.5
    #   K2  2*1/4 = 0.5         0
    # Greedy takes K1-R1 (2/3) and is left with K2-R2 (0): total 2/3.
    # Optimal is K1-R2 + K2-R1 = 1.0 -> R = 1/2, P = 1/2, F1 = 1/2.
    score = ceaf_e([{"a", "b", "c"}, {"d"}], [{"a", "b", "d"}, {"c"}])
    assert score.recall_num == pytest.approx(1.0)
    _assert_prf(score, 0.5, 0.5, 0.5)


# --------------------------------------------------------------------------------------------------------------------
# Kuhn-Munkres
# --------------------------------------------------------------------------------------------------------------------


def _total(weights: list[list[float]], pairs: list[tuple[int, int]]) -> float:
    return sum(weights[r][c] for r, c in pairs)


def _assert_valid_assignment(weights: list[list[float]], pairs: list[tuple[int, int]]) -> None:
    rows = [r for r, _ in pairs]
    cols = [c for _, c in pairs]
    assert len(set(rows)) == len(rows)
    assert len(set(cols)) == len(cols)
    assert len(pairs) <= min(len(weights), len(weights[0]) if weights else 0)


def _brute_force_best(weights: list[list[float]]) -> float:
    n_rows, n_cols = len(weights), len(weights[0])
    if n_rows <= n_cols:
        return max(sum(weights[r][c] for r, c in enumerate(p)) for p in itertools.permutations(range(n_cols), n_rows))
    return max(sum(weights[r][c] for c, r in enumerate(p)) for p in itertools.permutations(range(n_rows), n_cols))


def test_kuhn_munkres_square_matrix() -> None:
    # Permutation totals: 7+4+2=13, 7+1+3=11, 5+5+2=12, 5+1+9=15, 11+5+3=19, 11+4+9=24 -> unique best 24
    weights = [[7.0, 5.0, 11.0], [5.0, 4.0, 1.0], [9.0, 3.0, 2.0]]
    pairs = kuhn_munkres(weights)
    assert set(pairs) == {(0, 2), (1, 1), (2, 0)}
    assert len(pairs) == 3


def test_kuhn_munkres_optimum_is_not_greedy() -> None:
    # Greedy picks 0.9 then 0.0 = 0.9; the optimum is 0.8 + 0.8 = 1.6.
    weights = [[0.9, 0.8], [0.8, 0.0]]
    pairs = kuhn_munkres(weights)
    assert set(pairs) == {(0, 1), (1, 0)}
    assert _total(weights, pairs) == pytest.approx(1.6)


def test_kuhn_munkres_more_columns_than_rows() -> None:
    # Options: (0,1)+(1,2) = 11 is the unique best (next best 9).
    weights = [[1.0, 5.0, 3.0], [4.0, 2.0, 6.0]]
    pairs = kuhn_munkres(weights)
    _assert_valid_assignment(weights, pairs)
    assert set(pairs) == {(0, 1), (1, 2)}


def test_kuhn_munkres_more_rows_than_columns() -> None:
    # Transpose of the previous case: (1,0)+(2,1) = 11 is the unique best.
    weights = [[1.0, 4.0], [5.0, 2.0], [3.0, 6.0]]
    pairs = kuhn_munkres(weights)
    _assert_valid_assignment(weights, pairs)
    assert set(pairs) == {(1, 0), (2, 1)}


def test_kuhn_munkres_empty_matrix() -> None:
    assert kuhn_munkres([]) == []


@pytest.mark.parametrize(
    "weights",
    [
        [[0.2, 0.9, 0.4, 0.1], [0.8, 0.85, 0.0, 0.3], [0.5, 0.6, 0.7, 0.65]],
        [[0.3, 0.1], [0.9, 0.95], [0.4, 0.0], [0.7, 0.2]],
        [[1.0, 1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 1.0]],
    ],
)
def test_kuhn_munkres_matches_brute_force_total(weights: list[list[float]]) -> None:
    pairs = kuhn_munkres(weights)
    _assert_valid_assignment(weights, pairs)
    assert _total(weights, pairs) == pytest.approx(_brute_force_best(weights))


# --------------------------------------------------------------------------------------------------------------------
# CorefMetrics, CoNLL F1 and evaluate_partitions
# --------------------------------------------------------------------------------------------------------------------


def test_evaluate_partitions_pradhan_conll_f1_is_mean_of_three_f1s() -> None:
    metrics = evaluate_partitions(PRADHAN_GOLD, PRADHAN_PRED)
    assert metrics.muc == muc(PRADHAN_GOLD, PRADHAN_PRED)
    assert metrics.b_cubed == b_cubed(PRADHAN_GOLD, PRADHAN_PRED)
    assert metrics.ceaf_e == ceaf_e(PRADHAN_GOLD, PRADHAN_PRED)
    # (MUC 0.4 + B3 5/11 + CEAF-e 0.52) / 3
    assert metrics.conll_f1 == pytest.approx((0.4 + 5 / 11 + 0.52) / 3)


def test_evaluate_partitions_overmerge_conll_f1() -> None:
    metrics = evaluate_partitions(OVERMERGE_GOLD, OVERMERGE_PRED)
    # (MUC 18/19 + B3 14/19 + CEAF-e 2/3) / 3
    assert metrics.conll_f1 == pytest.approx((18 / 19 + 14 / 19 + 2 / 3) / 3)


def test_coref_metrics_conll_f1_from_scores() -> None:
    # MUC F1 = 1.0, B3 F1 = 0.5 (P = R = 0.5), CEAF-e F1 = 0.0 -> CoNLL = 0.5
    metrics = CorefMetrics(muc=Score(1, 1, 1, 1), b_cubed=Score(1, 2, 1, 2), ceaf_e=Score(0, 1, 0, 1))
    assert metrics.conll_f1 == pytest.approx(0.5)


def test_coref_metrics_defaults_and_frozen() -> None:
    metrics = CorefMetrics()
    assert metrics.muc == Score()
    assert metrics.b_cubed == Score()
    assert metrics.ceaf_e == Score()
    assert metrics.conll_f1 == 0.0
    with pytest.raises(dataclasses.FrozenInstanceError):
        metrics.muc = Score(1, 1, 1, 1)  # type: ignore[misc]


def test_coref_metrics_addition_is_component_wise() -> None:
    first = CorefMetrics(muc=Score(1, 2, 3, 4), b_cubed=Score(1, 1, 1, 1), ceaf_e=Score(0, 1, 0, 2))
    second = CorefMetrics(muc=Score(1, 1, 1, 1), b_cubed=Score(2, 3, 4, 5), ceaf_e=Score(1, 1, 1, 1))
    total = first + second
    assert total.muc == Score(2, 3, 4, 5)
    assert total.b_cubed == Score(3, 4, 5, 6)
    assert total.ceaf_e == Score(1, 2, 1, 3)


# --------------------------------------------------------------------------------------------------------------------
# Micro-averaging
# --------------------------------------------------------------------------------------------------------------------


def test_micro_average_sums_counts_and_differs_from_macro() -> None:
    # Doc 1: gold {a,b} vs predicted {a,b}         -> MUC recall 1/1, precision 1/1
    # Doc 2: gold {c,d,e,f,g} vs {c,d},{e},{f},{g} -> MUC recall (5-4)/(5-1) = 1/4, precision 1/1
    # Micro recall = (1 + 1) / (1 + 4) = 0.4; macro recall would be (1 + 0.25) / 2 = 0.625
    doc1 = evaluate_partitions([{"a", "b"}], [{"a", "b"}])
    doc2 = evaluate_partitions([{"c", "d", "e", "f", "g"}], [{"c", "d"}, {"e"}, {"f"}, {"g"}])
    assert doc2.muc.recall == pytest.approx(0.25)
    corpus = micro_average([doc1, doc2])
    assert corpus.muc == Score(precision_num=2.0, precision_den=2.0, recall_num=2.0, recall_den=5.0)
    assert corpus.muc.recall == pytest.approx(0.4)
    assert corpus.muc.recall != pytest.approx((doc1.muc.recall + doc2.muc.recall) / 2)
    assert corpus == doc1 + doc2


def test_micro_average_accepts_any_iterable() -> None:
    doc = evaluate_partitions(PRADHAN_GOLD, PRADHAN_PRED)
    assert micro_average(iter([doc])) == doc


def test_micro_average_of_nothing_is_zero() -> None:
    metrics = micro_average([])
    assert metrics == CorefMetrics()
    assert metrics.conll_f1 == 0.0


# --------------------------------------------------------------------------------------------------------------------
# Edge cases
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gold", "predicted"),
    [
        ([], []),
        ([], [{1, 2}, {3}]),
        ([{1, 2}, {3}], []),
    ],
    ids=["both-empty", "empty-gold", "empty-predicted"],
)
def test_empty_partitions_score_zero_without_errors(gold: list[set[int]], predicted: list[set[int]]) -> None:
    metrics = evaluate_partitions(gold, predicted)
    for score in (metrics.muc, metrics.b_cubed, metrics.ceaf_e):
        _assert_prf(score, 0.0, 0.0, 0.0)
    assert metrics.conll_f1 == 0.0


def test_empty_predicted_keeps_gold_denominators() -> None:
    # Gold {1,2},{3}: MUC recall den 1, B3 recall den 3 mentions, CEAF-e recall den 2 clusters; precision dens 0.
    metrics = evaluate_partitions([{1, 2}, {3}], [])
    assert metrics.muc == Score(recall_den=1.0)
    assert metrics.b_cubed == Score(recall_den=3.0)
    assert metrics.ceaf_e == Score(recall_den=2.0)


def test_identical_all_singleton_partitions() -> None:
    # MUC has 0/0 on both sides -> 0.0; B3 and CEAF-e are perfect.
    clusters = [{1}, {2}, {3}]
    metrics = evaluate_partitions(clusters, clusters)
    assert metrics.muc == Score()
    _assert_prf(metrics.muc, 0.0, 0.0, 0.0)
    _assert_prf(metrics.b_cubed, 1.0, 1.0, 1.0)
    _assert_prf(metrics.ceaf_e, 1.0, 1.0, 1.0)
    assert metrics.conll_f1 == pytest.approx(2 / 3)


def test_singleton_gold_against_one_merged_response() -> None:
    # gold {1},{2},{3}; response {1,2,3}
    # MUC: recall 0/0 -> 0; precision: {1,2,3} splits into 3 -> (3-3)/(3-1) = 0/2 -> 0
    # B3: recall 1+1+1 = 3 of 3 -> 1; precision (1+1+1)/3 = 1 of 3 -> 1/3; F1 = (2/3)/(4/3) = 0.5
    # CEAF-e: phi4(Ki, R) = 2/4 = 0.5, one-to-one -> 0.5; R = 0.5/3 = 1/6, P = 0.5/1 = 0.5, F1 = (1/6)/(2/3) = 0.25
    metrics = evaluate_partitions([{1}, {2}, {3}], [{1, 2, 3}])
    assert metrics.muc == Score(precision_num=0.0, precision_den=2.0, recall_num=0.0, recall_den=0.0)
    _assert_prf(metrics.muc, 0.0, 0.0, 0.0)
    _assert_prf(metrics.b_cubed, 1 / 3, 1.0, 0.5)
    _assert_prf(metrics.ceaf_e, 0.5, 1 / 6, 0.25)


def test_identical_partitions_score_one() -> None:
    clusters = [{(0, 1), (3, 4), (7, 9)}, {(5, 6), (10, 11)}, {(12, 13)}]
    metrics = evaluate_partitions(clusters, [set(c) for c in clusters])
    for score in (metrics.muc, metrics.b_cubed, metrics.ceaf_e):
        _assert_prf(score, 1.0, 1.0, 1.0)
    assert metrics.conll_f1 == pytest.approx(1.0)


def test_identical_partitions_ignore_cluster_order_and_container_type() -> None:
    gold = [("a", "b"), ("c", "d", "e")]
    predicted = [frozenset({"e", "d", "c"}), frozenset({"b", "a"})]
    assert evaluate_partitions(gold, predicted).conll_f1 == pytest.approx(1.0)


def test_disjoint_partitions_score_zero() -> None:
    metrics = evaluate_partitions([{1, 2}, {3, 4}], [{5, 6}, {7, 8}])
    for score in (metrics.muc, metrics.b_cubed, metrics.ceaf_e):
        _assert_prf(score, 0.0, 0.0, 0.0)
    assert metrics.conll_f1 == 0.0
