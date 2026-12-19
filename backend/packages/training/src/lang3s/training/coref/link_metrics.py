"""Link metrics and merge-threshold calibration for the coreference ranker.

Most anaphors have no antecedent, so antecedent accuracy rewards a ranker that never links. These metrics score the
links instead: an anaphor links when its best candidate beats its own no-antecedent score by more than a threshold
(``margin > threshold``), and the link is correct when that candidate is in the gold set. ``choose_threshold`` picks the
lowest threshold whose link precision reaches a target, which the neural pass then uses as its ``merge_threshold``.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

__all__ = ["LinkRecord", "choose_threshold", "link_metrics"]


@dataclass(frozen=True)
class LinkRecord:
    """One anaphor's best link.

    Attributes:
        margin: The best candidate's score minus the anaphor's no-antecedent score.
        best_is_gold: Whether the best candidate is in the gold set.
        has_gold_candidate: Whether a gold antecedent is among the candidates (the gold answer is not no-antecedent).
        kind: The anaphor kind (``"entity"`` or ``"nominal"``).
    """

    margin: float
    best_is_gold: bool
    has_gold_candidate: bool
    kind: str


def _rates(records: Sequence[LinkRecord], threshold: float) -> dict[str, Any]:
    anaphors = len(records)
    with_gold = sum(record.has_gold_candidate for record in records)
    links = [record for record in records if record.margin > threshold]
    correct = sum(record.best_is_gold for record in links)
    precision = correct / len(links) if links else 0.0
    recall = correct / with_gold if with_gold else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    no_antecedent_share = (anaphors - with_gold) / anaphors if anaphors else 0.0
    return {
        "anaphors": anaphors,
        "no_antecedent_share": no_antecedent_share,
        "no_antecedent_accuracy": no_antecedent_share,
        "link_precision": precision,
        "link_recall": recall,
        "link_f1": f1,
    }


def link_metrics(records: Sequence[LinkRecord], threshold: float) -> dict[str, Any]:
    """Link precision, recall and F1 at ``threshold`` and the always-no-antecedent baseline, overall and per kind.

    A link is an anaphor with ``margin > threshold``; it is correct when its best candidate is gold. Precision is over
    links (0.0 without any), recall over anaphors with a gold candidate (0.0 without any), and F1 is 0.0 when both
    are 0. ``no_antecedent_share`` (equal to ``no_antecedent_accuracy``) is the share of anaphors without a gold
    candidate. ``by_kind`` holds the same rates for each kind present.
    """
    by_kind: dict[str, list[LinkRecord]] = defaultdict(list)
    for record in records:
        by_kind[record.kind].append(record)
    return _rates(records, threshold) | {
        "by_kind": {kind: _rates(group, threshold) for kind, group in sorted(by_kind.items())}
    }


def choose_threshold(records: Sequence[LinkRecord], target_precision: float) -> float | None:
    """The lowest threshold with at least one link and link precision at least ``target_precision``, else ``None``.

    The candidates are 0.0 and every positive margin observed, so the threshold is never negative.
    """
    candidates = sorted({0.0, *(record.margin for record in records if record.margin > 0.0)})
    for threshold in candidates:
        links = [record for record in records if record.margin > threshold]
        if links and sum(record.best_is_gold for record in links) / len(links) >= target_precision:
            return float(threshold)
    return None
