"""Pure Ibis query builders for analytics. They return expressions and do no I/O."""

from collections.abc import Sequence

import ibis
import ibis.expr.types as ir


def counts(table: ir.Table, group_by: Sequence[str], limit: int) -> ir.Table:
    """Count the mentions, sentences and documents of ``table`` per ``group_by`` group.

    The result has the group columns then ``mention_count`` (rows), ``sentence_count`` (distinct ``document_id`` and
    ``sentence_id`` pairs, since a ``sentence_id`` is unique only within its document) and ``document_count``
    (distinct ``document_id`` values). It is sorted by ``mention_count`` descending, then by the group columns
    ascending in the given order with nulls last, and holds at most ``limit`` rows.
    """
    columns = list(group_by)
    # Both ids are free-form strings, so the key leads with the length of ``document_id`` to stay unambiguous: without
    # it, ("a:b", "c") and ("a", "b:c") would both become "a:b:c".
    document = table["document_id"].cast("string")
    sentence = document.length().cast("string").concat(":", document, ":", table["sentence_id"].cast("string"))
    # Ibis types a string concatenation as a plain ``StringValue``; it is a ``Column`` at runtime.
    assert isinstance(sentence, ir.Column)
    grouped = table.group_by(columns).aggregate(
        mention_count=table.count(),
        sentence_count=sentence.nunique(),
        document_count=table.document_id.nunique(),
    )
    return grouped.order_by(
        [ibis.desc("mention_count"), *(ibis.asc(column, nulls_first=False) for column in columns)]
    ).limit(limit)


def cooccurrence(table: ir.Table, by: str, top: int, min_count: int) -> ir.Table:
    """Count the sentences in which each pair of ``by`` items of ``table`` appears together.

    A sentence is identified by ``document_id`` and ``sentence_id``, and an item counts once per sentence. Rows with a
    null ``by`` are ignored. Only the ``top`` items found in the most sentences are paired, ties broken by item
    ascending. The result has the columns ``item_a``, ``item_b`` and ``count``, with ``item_a < item_b``, holds only
    pairs with ``count >= min_count``, and is sorted by ``count`` descending, then ``item_a`` and ``item_b`` ascending.
    """
    items = (
        table.filter(table[by].notnull()).select("document_id", "sentence_id", item=table[by].cast("string")).distinct()
    )
    kept = (
        items.group_by("item")
        .aggregate(frequency=items.count())
        .order_by([ibis.desc("frequency"), ibis.asc("item")])
        .limit(top)
        .select("item")
    )
    a = items.semi_join(kept, "item")
    b = a.view()
    pairs = a.join(
        b,
        [a.document_id == b.document_id, a.sentence_id == b.sentence_id, a.item < b.item],
    ).select(item_a=a.item, item_b=b.item)
    grouped = pairs.group_by(["item_a", "item_b"]).aggregate(count=pairs.count())
    return grouped.filter(ibis._["count"] >= min_count).order_by(
        [ibis.desc("count"), ibis.asc("item_a"), ibis.asc("item_b")]
    )


def with_node(table: ir.Table, rows: Sequence[tuple[str, int, str]]) -> ir.Table:
    """Add a string ``node`` column to ``table``: the ontology path that each row's ``mapping`` is mapped to.

    ``rows`` are ``(mapping, node_id, path)`` tuples. They are joined in as an ``ibis.memtable`` with an inner join on
    ``mapping``, so rows of ``table`` whose mapping is null or not mapped to a node are dropped. Only the first row for
    each mapping is used, so repeated mappings never duplicate rows of ``table``.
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
    joined = table.inner_join(nodes, table.mapping == nodes.node_mapping)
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
