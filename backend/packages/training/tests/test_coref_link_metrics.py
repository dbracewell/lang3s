"""Story 141 (AC1, AC2, AC5): link metrics and threshold selection for the coreference ranker.

Interface under test (approved design, module ``lang3s.training.coref.link_metrics``, pure functions):

- ``LinkRecord`` (frozen dataclass) per anaphor: ``margin`` (best candidate score minus the anaphor's no-antecedent
  score; the best candidate is the argmax over the candidates, excluding no-antecedent), ``best_is_gold`` (the best
  candidate is in the gold set), ``has_gold_candidate`` (a gold antecedent is among its candidates, i.e. the gold
  answer is not only no-antecedent) and ``kind`` (``"entity"`` or ``"nominal"``).
- ``link_metrics(records, threshold) -> dict`` with the keys ``anaphors``, ``no_antecedent_share``,
  ``no_antecedent_accuracy``, ``link_precision``, ``link_recall``, ``link_f1`` and ``by_kind`` (``{kind: same keys}``
  for each kind present). A link is ``margin > threshold`` (strict); a correct link is a link whose ``best_is_gold``.
  Precision is correct / links (0.0 without links), recall is correct / anaphors with a gold candidate (0.0 without
  any), F1 is their harmonic mean (0.0 when both are 0). ``no_antecedent_share`` is the share of anaphors without a
  gold candidate, and ``no_antecedent_accuracy`` (always answering no antecedent) equals it. No records: ``anaphors``
  0 and every rate 0.0.
- ``choose_threshold(records, target_precision) -> float | None``: the candidates are 0.0 and every observed positive
  margin; the lowest candidate whose link precision is at least the target, with at least one link, else ``None``.

Hand-built records only: no model, no download, no GPU. The module is imported inside each test, so its absence fails
each test rather than collection.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

RATE_KEYS = {
    "anaphors",
    "no_antecedent_share",
    "no_antecedent_accuracy",
    "link_precision",
    "link_recall",
    "link_f1",
}


def _module() -> Any:
    import lang3s.training.coref.link_metrics as link_metrics

    return link_metrics


def _r(margin: float, best_is_gold: bool, has_gold_candidate: bool, kind: str = "entity") -> Any:
    return _module().LinkRecord(
        margin=margin, best_is_gold=best_is_gold, has_gold_candidate=has_gold_candidate, kind=kind
    )


def _mixed() -> list[Any]:
    """Five anaphors: two entity anaphors with gold antecedents, three nominal ones (two whose gold is no antecedent).

    At threshold 0.0 the links are a (correct), b (wrong) and c (wrong, its gold is no antecedent); e is a missed gold.
    """
    return [
        _r(2.0, True, True, "entity"),  # a
        _r(1.0, False, True, "entity"),  # b
        _r(0.5, False, False, "nominal"),  # c
        _r(-1.0, False, False, "nominal"),  # d
        _r(-0.5, True, True, "nominal"),  # e
    ]


def _approx(expected: dict[str, float]) -> dict[str, Any]:
    return {key: pytest.approx(value) for key, value in expected.items()}


# --------------------------------------------------------------------------------------------------------------------
# AC1: LinkRecord
# --------------------------------------------------------------------------------------------------------------------


def test_link_record_holds_the_four_fields_and_is_frozen():
    record = _r(1.5, True, True, "nominal")

    assert (record.margin, record.best_is_gold, record.has_gold_candidate, record.kind) == (1.5, True, True, "nominal")
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.margin = 0.0  # type: ignore[misc]


# --------------------------------------------------------------------------------------------------------------------
# AC1: link_metrics, overall and per kind
# --------------------------------------------------------------------------------------------------------------------


def test_link_metrics_reports_exactly_the_rate_keys_and_by_kind():
    metrics = _module().link_metrics(_mixed(), 0.0)

    assert set(metrics) == RATE_KEYS | {"by_kind"}
    assert set(metrics["by_kind"]) == {"entity", "nominal"}
    for kind_metrics in metrics["by_kind"].values():
        assert set(kind_metrics) == RATE_KEYS


def test_link_metrics_overall_at_threshold_zero():
    metrics = _module().link_metrics(_mixed(), 0.0)

    overall = {key: metrics[key] for key in RATE_KEYS}
    assert overall == _approx(
        {
            "anaphors": 5,
            "no_antecedent_share": 2 / 5,
            "no_antecedent_accuracy": 2 / 5,
            "link_precision": 1 / 3,
            "link_recall": 1 / 3,
            "link_f1": 1 / 3,
        }
    )
    assert metrics["anaphors"] == 5


def test_link_metrics_per_kind_at_threshold_zero():
    by_kind = _module().link_metrics(_mixed(), 0.0)["by_kind"]

    assert by_kind["entity"] == _approx(
        {
            "anaphors": 2,
            "no_antecedent_share": 0.0,
            "no_antecedent_accuracy": 0.0,
            "link_precision": 0.5,
            "link_recall": 0.5,
            "link_f1": 0.5,
        }
    )
    assert by_kind["nominal"] == _approx(
        {
            "anaphors": 3,
            "no_antecedent_share": 2 / 3,
            "no_antecedent_accuracy": 2 / 3,
            "link_precision": 0.0,
            "link_recall": 0.0,
            "link_f1": 0.0,
        }
    )


def test_a_margin_equal_to_the_threshold_is_not_a_link():
    """At threshold 1.0, b (margin exactly 1.0) is no link: only a links, and it is correct."""
    metrics = _module().link_metrics(_mixed(), 1.0)

    assert metrics["link_precision"] == pytest.approx(1.0)
    assert metrics["link_recall"] == pytest.approx(1 / 3)
    assert metrics["link_f1"] == pytest.approx(0.5)
    assert metrics["by_kind"]["entity"]["link_precision"] == pytest.approx(1.0)
    assert metrics["by_kind"]["entity"]["link_recall"] == pytest.approx(0.5)
    assert metrics["by_kind"]["entity"]["link_f1"] == pytest.approx(2 / 3)


def test_the_no_antecedent_baseline_does_not_depend_on_the_threshold():
    module = _module()
    low, high = module.link_metrics(_mixed(), -10.0), module.link_metrics(_mixed(), 10.0)

    for key in ("anaphors", "no_antecedent_share", "no_antecedent_accuracy"):
        assert low[key] == pytest.approx(high[key])


def test_without_links_precision_recall_and_f1_are_zero():
    metrics = _module().link_metrics(_mixed(), 10.0)

    assert metrics["link_precision"] == 0.0
    assert metrics["link_recall"] == 0.0
    assert metrics["link_f1"] == 0.0


def test_a_wrong_link_for_an_anaphor_without_a_gold_candidate_lowers_precision_not_recall():
    """Recall counts only anaphors with a gold candidate; a link for a no-antecedent anaphor is a wrong link."""
    records = [_r(1.0, True, True), _r(1.0, False, False)]

    metrics = _module().link_metrics(records, 0.0)

    assert metrics["link_precision"] == pytest.approx(0.5)
    assert metrics["link_recall"] == pytest.approx(1.0)
    assert metrics["link_f1"] == pytest.approx(2 / 3)


def test_a_link_to_the_wrong_candidate_of_an_anaphor_with_a_gold_candidate_is_wrong():
    records = [_r(1.0, False, True), _r(-1.0, False, True)]

    metrics = _module().link_metrics(records, 0.0)

    assert metrics["link_precision"] == 0.0
    assert metrics["link_recall"] == 0.0
    assert metrics["link_f1"] == 0.0


def test_recall_is_zero_when_no_anaphor_has_a_gold_candidate():
    records = [_r(1.0, False, False), _r(-1.0, False, False)]

    metrics = _module().link_metrics(records, 0.0)

    assert metrics["link_recall"] == 0.0
    assert metrics["link_precision"] == 0.0
    assert metrics["no_antecedent_share"] == pytest.approx(1.0)
    assert metrics["no_antecedent_accuracy"] == pytest.approx(1.0)


def test_by_kind_lists_only_the_kinds_present():
    metrics = _module().link_metrics([_r(1.0, True, True, "nominal")], 0.0)

    assert set(metrics["by_kind"]) == {"nominal"}


def test_link_metrics_of_no_records_are_all_zero():
    metrics = _module().link_metrics([], 0.0)

    assert metrics["anaphors"] == 0
    for key in RATE_KEYS - {"anaphors"}:
        assert metrics[key] == 0.0, key
    assert metrics["by_kind"] == {}


# --------------------------------------------------------------------------------------------------------------------
# AC2: choose_threshold
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        # Candidates 0.0 (P 1/3), 0.5 (P 1/2), 1.0 (P 1), 2.0 (no links).
        (0.8, 1.0),
        (1.0, 1.0),
        (0.5, 0.5),  # precision exactly at the target is enough
        (0.3, 0.0),
    ],
)
def test_choose_threshold_is_the_lowest_candidate_reaching_the_target(target: float, expected: float):
    assert _module().choose_threshold(_mixed(), target) == pytest.approx(expected)


def test_choose_threshold_returns_zero_when_every_positive_margin_links_correctly():
    records = [_r(0.3, True, True), _r(0.7, True, True), _r(-0.2, False, False)]

    threshold = _module().choose_threshold(records, 0.8)

    assert threshold == 0.0
    assert isinstance(threshold, float)


def test_choose_threshold_is_none_when_every_link_is_wrong():
    records = [_r(0.4, False, True), _r(1.2, False, False), _r(-0.3, True, True)]

    assert _module().choose_threshold(records, 0.8) is None


def test_choose_threshold_never_picks_a_negative_threshold():
    """The correct anaphor has a negative margin: only a negative threshold would link it, and none is a candidate."""
    records = [_r(-1.0, True, True), _r(0.5, False, True)]

    assert _module().choose_threshold(records, 0.5) is None


def test_choose_threshold_needs_at_least_one_link():
    """Only negative margins: threshold 0.0 links nothing, so it does not count as reaching the target."""
    records = [_r(-1.0, False, False), _r(-2.0, True, True)]

    assert _module().choose_threshold(records, 0.8) is None


def test_choose_threshold_of_no_records_is_none():
    assert _module().choose_threshold([], 0.8) is None


def test_choose_threshold_result_reaches_the_target_at_that_threshold():
    module = _module()
    records = _mixed()

    threshold = module.choose_threshold(records, 0.8)

    assert threshold is not None
    assert module.link_metrics(records, threshold)["link_precision"] >= 0.8
