"""Measures of how good a ranking is."""

import math
from collections.abc import Collection, Iterable, Sequence

import numpy as np


def ndcg(ranking: Sequence[str], relevant: Collection[str], k: int) -> float:
    """Return nDCG@k, where a passage is either relevant or not."""
    gain = sum(_discount(rank) for rank, id_ in enumerate(ranking[:k]) if id_ in relevant)
    return gain / sum(map(_discount, range(min(k, len(relevant)))))


def _discount(rank: int) -> float:
    return 1 / math.log2(rank + 2)


def recall(ranking: Sequence[str], relevant: Collection[str], k: int) -> float:
    """Return the share of the relevant passages that are in the first ``k``."""
    return len(set(ranking[:k]) & set(relevant)) / len(relevant)


def rank_passages(document_ids: Iterable[str]) -> list[str]:
    """Return each passage once, at the place of its best sentence."""
    return list(dict.fromkeys(document_ids))


def kept_share(similarities: np.ndarray, minimum: float) -> float:
    """Return the share of ``similarities`` that are at least ``minimum``, or NaN if there are none."""
    return float(np.mean(similarities >= minimum)) if similarities.size else math.nan
