"""Story 055-analytics-query-runner, AC4: ``queries.counts`` is a pure Ibis builder.

(``queries.with_node`` is covered in ``test_analytics_counts_by_node.py``.)

Interface under test:

- ``lang3s.services.domain.analytics.queries.counts(table, group_by: Sequence[str], limit: int)`` returns an Ibis
  table expression (no I/O): rows grouped by ``group_by`` with the group columns then ``mention_count`` (rows),
  ``sentence_count`` (distinct ``(document_id, sentence_id)`` pairs, since a ``sentence_id`` is unique only within its
  document) and ``document_count`` (distinct ``document_id``). Rows are sorted by ``mention_count`` descending, then by
  the group columns ascending in the requested order with nulls last, and cut to ``limit`` rows.

Inputs are built with ``ibis.memtable`` (or an unbound ``ibis.table`` to prove no I/O happens). No models, GPU,
network or database are used.
"""

from typing import Any

import ibis
import ibis.expr.types as ir
import pytest

from lang3s.services.domain.analytics.queries import counts

SCHEMA = {
    "batch": "int64",
    "type": "string",
    "value": "string",
    "mapping": "string",
    "document_id": "string",
    "sentence_id": "string",
}

Row = tuple[Any, ...]


def _table(rows: list[Row]) -> ir.Table:
    """Build a memtable from ``(batch, type, value, mapping[, document_id, sentence_id])`` tuples.

    Rows without ids all sit in sentence ``s1`` of document ``d1``.
    """
    columns: dict[str, list[Any]] = {name: [] for name in SCHEMA}
    for row in rows:
        full = row if len(row) == 6 else (*row, "d1", "s1")
        for name, value in zip(SCHEMA, full, strict=True):
            columns[name].append(value)
    return ibis.memtable(columns, schema=ibis.schema(SCHEMA))


def _rows(expr: ir.Table) -> list[dict[str, Any]]:
    return expr.to_pyarrow().to_pylist()


def _n(mention: int, sentence: int, document: int) -> dict[str, int]:
    return {"mention_count": mention, "sentence_count": sentence, "document_count": document}


ONE = _n(1, 1, 1)

# batch 1: entity/PERSON x3 (m1) in d1/s1, d1/s1, d1/s2; entity/ORG x2 in d1/s1, d2/s1; token/the x1 in d1/s2
# batch 2: token/the x2 in d3/s1, d3/s1; entity/PERSON x1 (m1) in d3/s2
FIXTURE: list[Row] = [
    (1, "entity", "PERSON", "m1", "d1", "s1"),
    (1, "entity", "PERSON", "m1", "d1", "s1"),
    (1, "entity", "PERSON", "m1", "d1", "s2"),
    (1, "entity", "ORG", None, "d1", "s1"),
    (1, "entity", "ORG", None, "d2", "s1"),
    (1, "token", "the", None, "d1", "s2"),
    (2, "token", "the", None, "d3", "s1"),
    (2, "token", "the", None, "d3", "s1"),
    (2, "entity", "PERSON", "m1", "d3", "s2"),
]


# --------------------------------------------------------------------------------------------------------------------
# Pure Ibis: returns an expression, no I/O
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_returns_an_ibis_table_expression():
    assert isinstance(counts(_table(FIXTURE), ["type"], 10), ir.Table)


def test_ac4_builds_on_an_unbound_table_without_any_backend():
    # An unbound table has no data and no backend: building the expression must not touch I/O.
    unbound = ibis.table(ibis.schema(SCHEMA), name="annotations")

    expr = counts(unbound, ["type", "value"], 5)

    assert isinstance(expr, ir.Table)
    assert list(expr.columns) == ["type", "value", "mention_count", "sentence_count", "document_count"]


def test_ac4_output_columns_are_group_columns_then_the_three_counts():
    assert list(counts(_table(FIXTURE), ["value", "type"], 10).columns) == [
        "value",
        "type",
        "mention_count",
        "sentence_count",
        "document_count",
    ]


# --------------------------------------------------------------------------------------------------------------------
# Grouping
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_groups_by_one_column():
    # entity: sentences d1/s1, d1/s2, d2/s1, d3/s2 in d1, d2, d3; token: sentences d1/s2, d3/s1 in d1, d3
    assert _rows(counts(_table(FIXTURE), ["type"], 10)) == [
        {"type": "entity", **_n(6, 4, 3)},
        {"type": "token", **_n(3, 2, 2)},
    ]


def test_ac4_groups_by_an_integer_column():
    # batch 1: sentences d1/s1, d1/s2, d2/s1 in d1, d2; batch 2: sentences d3/s1, d3/s2 in d3
    assert _rows(counts(_table(FIXTURE), ["batch"], 10)) == [
        {"batch": 1, **_n(6, 3, 2)},
        {"batch": 2, **_n(3, 2, 1)},
    ]


def test_ac4_groups_by_several_columns():
    assert _rows(counts(_table(FIXTURE), ["type", "value"], 10)) == [
        {"type": "entity", "value": "PERSON", **_n(4, 3, 2)},
        {"type": "token", "value": "the", **_n(3, 2, 2)},
        {"type": "entity", "value": "ORG", **_n(2, 2, 2)},
    ]


def test_ac4_null_is_its_own_group():
    # null mapping: ORG x2 and the x3, in sentences d1/s1, d2/s1, d1/s2, d3/s1 of d1, d2, d3
    assert _rows(counts(_table(FIXTURE), ["mapping"], 10)) == [
        {"mapping": None, **_n(5, 4, 3)},
        {"mapping": "m1", **_n(4, 3, 2)},
    ]


def test_ac4_empty_table_gives_no_rows():
    assert _rows(counts(_table([]), ["type"], 10)) == []


# --------------------------------------------------------------------------------------------------------------------
# sentence_count and document_count
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_same_sentence_id_in_two_documents_counts_as_two_sentences():
    rows: list[Row] = [(1, "entity", "PERSON", None, "d1", "0"), (1, "entity", "PERSON", None, "d2", "0")]
    assert _rows(counts(_table(rows), ["type"], 10)) == [{"type": "entity", **_n(2, 2, 2)}]


def test_ac4_repeated_mentions_in_one_sentence_count_as_one_sentence():
    rows: list[Row] = [(1, "entity", "PERSON", None, "d1", "0")] * 3
    assert _rows(counts(_table(rows), ["type"], 10)) == [{"type": "entity", **_n(3, 1, 1)}]


def test_ac4_document_count_is_distinct_documents():
    rows: list[Row] = [
        (1, "entity", "PERSON", None, "d1", "0"),
        (1, "entity", "PERSON", None, "d1", "1"),
        (1, "entity", "PERSON", None, "d1", "2"),
        (1, "entity", "PERSON", None, "d2", "0"),
    ]
    assert _rows(counts(_table(rows), ["type"], 10)) == [{"type": "entity", **_n(4, 4, 2)}]


def test_ac4_document_and_sentence_ids_do_not_collide_when_joined():
    # ("d1", "12") and ("d11", "2") concatenate to the same "d112" without a separator: still two sentences.
    rows: list[Row] = [(1, "entity", "PERSON", None, "d1", "12"), (1, "entity", "PERSON", None, "d11", "2")]
    assert _rows(counts(_table(rows), ["type"], 10)) == [{"type": "entity", **_n(2, 2, 2)}]


def test_ac4_ids_containing_the_separator_do_not_collide():
    # ("a:b", "c") and ("a", "b:c") both join to "a:b:c" with a plain ":" separator: still two sentences.
    rows: list[Row] = [(1, "entity", "PERSON", None, "a:b", "c"), (1, "entity", "PERSON", None, "a", "b:c")]
    assert _rows(counts(_table(rows), ["type"], 10)) == [{"type": "entity", **_n(2, 2, 2)}]


def test_ac4_counts_are_per_group():
    rows: list[Row] = [
        (1, "entity", "PERSON", None, "d1", "0"),
        (1, "token", "the", None, "d1", "0"),
        (1, "token", "the", None, "d2", "0"),
    ]
    assert _rows(counts(_table(rows), ["type"], 10)) == [
        {"type": "token", **_n(2, 2, 2)},
        {"type": "entity", **_n(1, 1, 1)},
    ]


def test_ac4_sorts_by_mention_count_not_by_sentence_or_document_count():
    # "a" has more mentions but fewer sentences and documents than "b".
    rows: list[Row] = [(1, "a", None, None, "d1", "0")] * 3 + [
        (1, "b", None, None, "d1", "0"),
        (1, "b", None, None, "d2", "0"),
    ]
    assert _rows(counts(_table(rows), ["type"], 10)) == [
        {"type": "a", **_n(3, 1, 1)},
        {"type": "b", **_n(2, 2, 2)},
    ]


# --------------------------------------------------------------------------------------------------------------------
# Sort order: mention_count desc, then group columns asc in the requested order, nulls last
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_sorts_by_mention_count_descending():
    rows: list[Row] = [(1, "a", None, None)] + [(1, "b", None, None)] * 3 + [(1, "c", None, None)] * 2
    assert [r["mention_count"] for r in _rows(counts(_table(rows), ["type"], 10))] == [3, 2, 1]


def test_ac4_ties_are_sorted_by_group_column_ascending():
    rows: list[Row] = [(1, "c", None, None), (1, "a", None, None), (1, "b", None, None)]
    assert _rows(counts(_table(rows), ["type"], 10)) == [
        {"type": "a", **ONE},
        {"type": "b", **ONE},
        {"type": "c", **ONE},
    ]


def test_ac4_ties_put_nulls_last():
    rows: list[Row] = [(1, None, None, None), (1, "b", None, None), (1, "a", None, None)]
    assert _rows(counts(_table(rows), ["type"], 10)) == [
        {"type": "a", **ONE},
        {"type": "b", **ONE},
        {"type": None, **ONE},
    ]


def test_ac4_ties_on_second_group_column_put_nulls_last():
    rows: list[Row] = [(1, "entity", None, None), (1, "entity", "ORG", None)]
    assert _rows(counts(_table(rows), ["type", "value"], 10)) == [
        {"type": "entity", "value": "ORG", **ONE},
        {"type": "entity", "value": None, **ONE},
    ]


def test_ac4_ties_are_sorted_by_group_columns_in_the_requested_order():
    rows: list[Row] = [(1, "b", "x", None), (1, "a", "y", None)]

    by_type_first = _rows(counts(_table(rows), ["type", "value"], 10))
    by_value_first = _rows(counts(_table(rows), ["value", "type"], 10))

    assert [(r["type"], r["value"]) for r in by_type_first] == [("a", "y"), ("b", "x")]
    assert [(r["value"], r["type"]) for r in by_value_first] == [("x", "b"), ("y", "a")]


def test_ac4_ties_on_first_column_fall_back_to_second_column():
    rows: list[Row] = [(1, "a", "z", None), (1, "a", "x", None), (1, "b", "y", None)]
    assert _rows(counts(_table(rows), ["type", "value"], 10)) == [
        {"type": "a", "value": "x", **ONE},
        {"type": "a", "value": "z", **ONE},
        {"type": "b", "value": "y", **ONE},
    ]


def test_ac4_integer_ties_sort_numerically():
    rows: list[Row] = [(10, "x", None, None), (2, "x", None, None), (1, "x", None, None)]
    assert [r["batch"] for r in _rows(counts(_table(rows), ["batch"], 10))] == [1, 2, 10]


# --------------------------------------------------------------------------------------------------------------------
# limit
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_limit_keeps_the_top_rows():
    rows: list[Row] = [(1, "a", None, None)] + [(1, "b", None, None)] * 3 + [(1, "c", None, None)] * 2
    # Every row sits in d1/s1, so each group has one sentence and one document.
    assert _rows(counts(_table(rows), ["type"], 2)) == [
        {"type": "b", **_n(3, 1, 1)},
        {"type": "c", **_n(2, 1, 1)},
    ]


def test_ac4_limit_one():
    assert _rows(counts(_table(FIXTURE), ["type", "value"], 1)) == [
        {"type": "entity", "value": "PERSON", **_n(4, 3, 2)},
    ]


def test_ac4_limit_applies_after_the_tie_break():
    rows: list[Row] = [(1, "c", None, None), (1, "a", None, None), (1, "b", None, None)]
    assert _rows(counts(_table(rows), ["type"], 2)) == [
        {"type": "a", **ONE},
        {"type": "b", **ONE},
    ]


@pytest.mark.parametrize("limit", [3, 4, 1000])
def test_ac4_limit_at_or_above_group_count_returns_every_group(limit: int):
    assert len(_rows(counts(_table(FIXTURE), ["type", "value"], limit))) == 3
