"""Pure Ibis query builders for analytics. They return expressions and do no I/O."""

from collections.abc import Sequence

import ibis
import ibis.expr.types as ir


def counts(table: ir.Table, group_by: Sequence[str], limit: int) -> ir.Table:
    """Count rows of ``table`` per ``group_by`` group.

    The result has the group columns then ``count``, sorted by ``count`` descending, then by the group columns
    ascending in the given order with nulls last, and holds at most ``limit`` rows.
    """
    columns = list(group_by)
    grouped = table.group_by(columns).aggregate(count=table.count())
    return grouped.order_by([ibis.desc("count"), *(ibis.asc(column, nulls_first=False) for column in columns)]).limit(
        limit
    )


def with_node(table: ir.Table, rows: Sequence[tuple[str, int, str]]) -> ir.Table:
    """Add a string ``node`` column to ``table``: the ontology path that each row's ``mapping`` is mapped to.

    ``rows`` are ``(mapping, node_id, path)`` tuples. They are joined in as an ``ibis.memtable`` with a left join on
    ``mapping``, so every row of ``table`` is kept and ``node`` is null when its mapping is not mapped. Only the first
    row for each mapping is used, so repeated mappings never duplicate rows of ``table``.
    """
    unique: dict[str, tuple[str, int, str]] = {}
    for mapping, node_id, path in rows:
        unique.setdefault(mapping, (mapping, node_id, path))
    nodes = ibis.memtable(
        {
            "node_mapping": [row[0] for row in unique.values()],
            "node_id": [row[1] for row in unique.values()],
            "node": [row[2] for row in unique.values()],
        },
        schema={"node_mapping": "string", "node_id": "int64", "node": "string"},
    )
    joined = table.left_join(nodes, table.mapping == nodes.node_mapping)
    return joined.select(*table.columns, "node")


def rollup_node(table: ir.Table, depth: int) -> ir.Table:
    """Replace the ``node`` column of ``table`` with its first ``depth`` dot-separated path labels.

    Paths with no more than ``depth`` labels are unchanged and a null ``node`` stays null. The columns keep their
    names and order.
    """
    node: ir.StringValue = table["node"].cast("string")
    labels = node.split(".")[:depth]
    # Ibis types an array slice as a plain ``Value``; it is an ``ArrayValue`` at runtime.
    assert isinstance(labels, ir.ArrayValue)
    rolled = labels.join(".")
    return table.mutate(node=rolled)
