"""Pure-Python CoNLL-2012 coreference metrics: MUC, B3, CEAF-e and CoNLL F1.

A partition is a sequence of clusters, each a collection of hashable mention keys (token spans, head token indices,
...). Every metric returns a ``Score`` that keeps its precision and recall numerators and denominators, so document
scores add up to corpus-level micro averages. The definitions follow the reference scorer (Pradhan et al., 2014):

- MUC (Vilain et al., 1995) counts links; a mention missing from the other partition is its own partition.
- B3 (Bagga and Baldwin, 1998) averages per-mention overlap over all mentions, singletons included.
- CEAF-e (Luo, 2005) aligns entities one-to-one with ``phi4 = 2|K & R| / (|K| + |R|)``, using the optimal
  Kuhn-Munkres alignment rather than a greedy one.

CoNLL F1 is the unweighted mean of the three F1 scores. Empty clusters are ignored and every zero denominator scores
``0.0`` instead of raising.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Hashable, Iterable, Sequence
from dataclasses import dataclass, field

__all__ = [
    "CorefMetrics",
    "Score",
    "b_cubed",
    "ceaf_e",
    "evaluate_partitions",
    "kuhn_munkres",
    "micro_average",
    "muc",
]

Partition = Sequence[Collection[Hashable]]


@dataclass(frozen=True)
class Score:
    """Precision and recall as numerator/denominator pairs, so scores add up for micro-averaging."""

    precision_num: float = 0.0
    precision_den: float = 0.0
    recall_num: float = 0.0
    recall_den: float = 0.0

    @property
    def precision(self) -> float:
        """Precision, or ``0.0`` when nothing was predicted."""
        return self.precision_num / self.precision_den if self.precision_den else 0.0

    @property
    def recall(self) -> float:
        """Recall, or ``0.0`` when there is no gold."""
        return self.recall_num / self.recall_den if self.recall_den else 0.0

    @property
    def f1(self) -> float:
        """Harmonic mean of precision and recall, or ``0.0`` when both are zero."""
        precision, recall = self.precision, self.recall
        return 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    def __add__(self, other: Score) -> Score:
        return Score(
            precision_num=self.precision_num + other.precision_num,
            precision_den=self.precision_den + other.precision_den,
            recall_num=self.recall_num + other.recall_num,
            recall_den=self.recall_den + other.recall_den,
        )


@dataclass(frozen=True)
class CorefMetrics:
    """MUC, B3 and CEAF-e scores of one document or a micro-averaged corpus."""

    muc: Score = field(default_factory=Score)
    b_cubed: Score = field(default_factory=Score)
    ceaf_e: Score = field(default_factory=Score)

    @property
    def conll_f1(self) -> float:
        """The CoNLL F1: the mean of the MUC, B3 and CEAF-e F1 scores."""
        return (self.muc.f1 + self.b_cubed.f1 + self.ceaf_e.f1) / 3

    def __add__(self, other: CorefMetrics) -> CorefMetrics:
        return CorefMetrics(
            muc=self.muc + other.muc,
            b_cubed=self.b_cubed + other.b_cubed,
            ceaf_e=self.ceaf_e + other.ceaf_e,
        )


def _clusters(partition: Partition) -> list[frozenset[Hashable]]:
    """The non-empty clusters of ``partition`` as frozensets."""
    return [frozenset(cluster) for cluster in partition if cluster]


def _muc_side(keys: list[frozenset[Hashable]], responses: list[frozenset[Hashable]]) -> tuple[float, float]:
    """MUC numerator and denominator of ``keys`` partitioned by ``responses``."""
    cluster_of = {mention: index for index, cluster in enumerate(responses) for mention in cluster}
    numerator = denominator = 0
    for key in keys:
        matched = {cluster_of[m] for m in key if m in cluster_of}
        unmatched = sum(1 for m in key if m not in cluster_of)
        numerator += len(key) - len(matched) - unmatched
        denominator += len(key) - 1
    return float(numerator), float(denominator)


def muc(gold: Partition, predicted: Partition) -> Score:
    """Link-based MUC score of ``predicted`` against ``gold``."""
    keys, responses = _clusters(gold), _clusters(predicted)
    recall_num, recall_den = _muc_side(keys, responses)
    precision_num, precision_den = _muc_side(responses, keys)
    return Score(precision_num, precision_den, recall_num, recall_den)


def _b_cubed_side(keys: list[frozenset[Hashable]], responses: list[frozenset[Hashable]]) -> tuple[float, float]:
    """B3 numerator and denominator of ``keys`` against ``responses``."""
    numerator = sum(len(key & response) ** 2 / len(key) for key in keys for response in responses)
    return float(numerator), float(sum(len(key) for key in keys))


def b_cubed(gold: Partition, predicted: Partition) -> Score:
    """Mention-based B3 score of ``predicted`` against ``gold`` (singletons count)."""
    keys, responses = _clusters(gold), _clusters(predicted)
    recall_num, recall_den = _b_cubed_side(keys, responses)
    precision_num, precision_den = _b_cubed_side(responses, keys)
    return Score(precision_num, precision_den, recall_num, recall_den)


def _phi4(key: frozenset[Hashable], response: frozenset[Hashable]) -> float:
    return 2 * len(key & response) / (len(key) + len(response))


def ceaf_e(gold: Partition, predicted: Partition) -> Score:
    """Entity-based CEAF score (``phi4`` similarity) under the optimal one-to-one entity alignment."""
    keys, responses = _clusters(gold), _clusters(predicted)
    similarity = [[_phi4(key, response) for response in responses] for key in keys]
    total = sum(similarity[row][col] for row, col in kuhn_munkres(similarity))
    return Score(float(total), float(len(responses)), float(total), float(len(keys)))


def kuhn_munkres(weights: Sequence[Sequence[float]]) -> list[tuple[int, int]]:
    """Maximum-weight one-to-one assignment of rows to columns (Hungarian algorithm with potentials, O(n^2 m)).

    Args:
        weights: A possibly rectangular matrix of real-valued weights.

    Returns:
        ``(row, column)`` pairs; every row is assigned when there are at most as many rows as columns, otherwise
        every column.
    """
    if not weights or not weights[0]:
        return []
    transposed = len(weights) > len(weights[0])
    matrix = [list(column) for column in zip(*weights, strict=True)] if transposed else [list(r) for r in weights]
    n_rows, n_cols = len(matrix), len(matrix[0])
    # Minimize the negated weights; index 0 is the virtual row/column of the 1-based formulation.
    row_potential = [0.0] * (n_rows + 1)
    col_potential = [0.0] * (n_cols + 1)
    row_of_col = [0] * (n_cols + 1)
    previous_col = [0] * (n_cols + 1)
    for row in range(1, n_rows + 1):
        row_of_col[0] = row
        col = 0
        min_slack = [math.inf] * (n_cols + 1)
        visited = [False] * (n_cols + 1)
        while True:
            visited[col] = True
            current_row = row_of_col[col]
            delta, next_col = math.inf, 0
            for j in range(1, n_cols + 1):
                if visited[j]:
                    continue
                slack = -matrix[current_row - 1][j - 1] - row_potential[current_row] - col_potential[j]
                if slack < min_slack[j]:
                    min_slack[j], previous_col[j] = slack, col
                if min_slack[j] < delta:
                    delta, next_col = min_slack[j], j
            for j in range(n_cols + 1):
                if visited[j]:
                    row_potential[row_of_col[j]] += delta
                    col_potential[j] -= delta
                else:
                    min_slack[j] -= delta
            col = next_col
            if row_of_col[col] == 0:
                break
        while col:
            prior = previous_col[col]
            row_of_col[col] = row_of_col[prior]
            col = prior
    pairs = [(row_of_col[j] - 1, j - 1) for j in range(1, n_cols + 1) if row_of_col[j]]
    return [(c, r) for r, c in pairs] if transposed else pairs


def evaluate_partitions(gold: Partition, predicted: Partition) -> CorefMetrics:
    """MUC, B3 and CEAF-e scores of ``predicted`` against ``gold``."""
    return CorefMetrics(muc=muc(gold, predicted), b_cubed=b_cubed(gold, predicted), ceaf_e=ceaf_e(gold, predicted))


def micro_average(metrics: Iterable[CorefMetrics]) -> CorefMetrics:
    """Micro-average ``metrics`` by summing their numerators and denominators."""
    return sum(metrics, CorefMetrics())
