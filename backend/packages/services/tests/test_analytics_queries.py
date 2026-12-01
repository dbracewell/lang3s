"""Story 055-analytics-query-runner, AC4: ``queries.counts`` is a pure Ibis builder.

Interface under test (agreed design):

- ``lang3s.services.domain.analytics.queries.counts(table, group_by: Sequence[str], limit: int)`` returns an Ibis
  table expression (no I/O): rows grouped by ``group_by`` with a ``count`` column, sorted by ``count`` descending, then
  by the group columns ascending in the requested order with nulls last, and cut to ``limit`` rows.

Inputs are built with ``ibis.memtable`` (or an unbound ``ibis.table`` to prove no I/O happens). No models, GPU,
network or database are used.
"""

from typing import Any

import ibis
import ibis.expr.types as ir
import pytest

from lang3s.services.domain.analytics.queries import counts

SCHEMA = {"batch": "int64", "type": "string", "value": "string", "mapping": "string"}


def _table(rows: list[tuple[int, str | None, str | None, str | None]]) -> ir.Table:
    columns: dict[str, list[Any]] = {name: [] for name in SCHEMA}
    for batch, type_, value, mapping in rows:
        columns["batch"].append(batch)
        columns["type"].append(type_)
        columns["value"].append(value)
        columns["mapping"].append(mapping)
    return ibis.memtable(columns, schema=ibis.schema(SCHEMA))


def _rows(expr: ir.Table) -> list[dict[str, Any]]:
    return expr.to_pyarrow().to_pylist()


# batch 1: entity/PERSON x3 (m1), entity/ORG x2, token/the x1; batch 2: token/the x2, entity/PERSON x1
FIXTURE = (
    [(1, "entity", "PERSON", "m1")] * 3
    + [(1, "entity", "ORG", None)] * 2
    + [(1, "token", "the", None)]
    + [(2, "token", "the", None)] * 2
    + [(2, "entity", "PERSON", "m1")]
)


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
    assert list(expr.columns) == ["type", "value", "count"]


def test_ac4_output_columns_are_group_columns_then_count():
    assert list(counts(_table(FIXTURE), ["value", "type"], 10).columns) == ["value", "type", "count"]


# --------------------------------------------------------------------------------------------------------------------
# Grouping
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_groups_by_one_column():
    assert _rows(counts(_table(FIXTURE), ["type"], 10)) == [
        {"type": "entity", "count": 6},
        {"type": "token", "count": 3},
    ]


def test_ac4_groups_by_an_integer_column():
    assert _rows(counts(_table(FIXTURE), ["batch"], 10)) == [
        {"batch": 1, "count": 6},
        {"batch": 2, "count": 3},
    ]


def test_ac4_groups_by_several_columns():
    assert _rows(counts(_table(FIXTURE), ["type", "value"], 10)) == [
        {"type": "entity", "value": "PERSON", "count": 4},
        {"type": "token", "value": "the", "count": 3},
        {"type": "entity", "value": "ORG", "count": 2},
    ]


def test_ac4_null_is_its_own_group():
    assert _rows(counts(_table(FIXTURE), ["mapping"], 10)) == [
        {"mapping": None, "count": 5},
        {"mapping": "m1", "count": 4},
    ]


def test_ac4_empty_table_gives_no_rows():
    assert _rows(counts(_table([]), ["type"], 10)) == []


# --------------------------------------------------------------------------------------------------------------------
# Sort order: count desc, then group columns asc in the requested order, nulls last
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_sorts_by_count_descending():
    rows = [(1, "a", None, None)] + [(1, "b", None, None)] * 3 + [(1, "c", None, None)] * 2
    assert [r["count"] for r in _rows(counts(_table(rows), ["type"], 10))] == [3, 2, 1]


def test_ac4_ties_are_sorted_by_group_column_ascending():
    rows = [(1, "c", None, None), (1, "a", None, None), (1, "b", None, None)]
    assert _rows(counts(_table(rows), ["type"], 10)) == [
        {"type": "a", "count": 1},
        {"type": "b", "count": 1},
        {"type": "c", "count": 1},
    ]


def test_ac4_ties_put_nulls_last():
    rows = [(1, None, None, None), (1, "b", None, None), (1, "a", None, None)]
    assert _rows(counts(_table(rows), ["type"], 10)) == [
        {"type": "a", "count": 1},
        {"type": "b", "count": 1},
        {"type": None, "count": 1},
    ]


def test_ac4_ties_on_second_group_column_put_nulls_last():
    rows = [(1, "entity", None, None), (1, "entity", "ORG", None)]
    assert _rows(counts(_table(rows), ["type", "value"], 10)) == [
        {"type": "entity", "value": "ORG", "count": 1},
        {"type": "entity", "value": None, "count": 1},
    ]


def test_ac4_ties_are_sorted_by_group_columns_in_the_requested_order():
    rows = [(1, "b", "x", None), (1, "a", "y", None)]

    by_type_first = _rows(counts(_table(rows), ["type", "value"], 10))
    by_value_first = _rows(counts(_table(rows), ["value", "type"], 10))

    assert [(r["type"], r["value"]) for r in by_type_first] == [("a", "y"), ("b", "x")]
    assert [(r["value"], r["type"]) for r in by_value_first] == [("x", "b"), ("y", "a")]


def test_ac4_ties_on_first_column_fall_back_to_second_column():
    rows = [(1, "a", "z", None), (1, "a", "x", None), (1, "b", "y", None)]
    assert _rows(counts(_table(rows), ["type", "value"], 10)) == [
        {"type": "a", "value": "x", "count": 1},
        {"type": "a", "value": "z", "count": 1},
        {"type": "b", "value": "y", "count": 1},
    ]


def test_ac4_integer_ties_sort_numerically():
    rows = [(10, "x", None, None), (2, "x", None, None), (1, "x", None, None)]
    assert [r["batch"] for r in _rows(counts(_table(rows), ["batch"], 10))] == [1, 2, 10]


# --------------------------------------------------------------------------------------------------------------------
# limit
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_limit_keeps_the_top_rows():
    rows = [(1, "a", None, None)] + [(1, "b", None, None)] * 3 + [(1, "c", None, None)] * 2
    assert _rows(counts(_table(rows), ["type"], 2)) == [
        {"type": "b", "count": 3},
        {"type": "c", "count": 2},
    ]


def test_ac4_limit_one():
    assert _rows(counts(_table(FIXTURE), ["type", "value"], 1)) == [
        {"type": "entity", "value": "PERSON", "count": 4},
    ]


def test_ac4_limit_applies_after_the_tie_break():
    rows = [(1, "c", None, None), (1, "a", None, None), (1, "b", None, None)]
    assert _rows(counts(_table(rows), ["type"], 2)) == [
        {"type": "a", "count": 1},
        {"type": "b", "count": 1},
    ]


@pytest.mark.parametrize("limit", [3, 4, 1000])
def test_ac4_limit_at_or_above_group_count_returns_every_group(limit: int):
    assert len(_rows(counts(_table(FIXTURE), ["type", "value"], limit))) == 3
