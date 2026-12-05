"""Pure Ibis query builders for analytics. They return expressions and do no I/O."""

from collections.abc import Sequence

import ibis
import ibis.expr.types as ir

type OntologyRow = tuple[int, str, str, str | None]
"""An ontology ``(node_id, path, name, mapping)`` row, such as ``ontology.schemas.OntologyNodeMapping``.

It is a plain tuple type so that analytics never imports the ontology domain or the database layer.
"""


def sentence_key(table: ir.Table) -> ir.Column:
    """Return a string column that identifies each row's sentence by its ``document_id`` and ``sentence_id``.

    A ``sentence_id`` is unique only within its document, so both ids are part of the key.
    """
    # Both ids are free-form strings, so the key leads with the length of ``document_id`` to stay unambiguous: without
    # it, ("a:b", "c") and ("a", "b:c") would both become "a:b:c".
    document = table["document_id"].cast("string")
    sentence = document.length().cast("string").concat(":", document, ":", table["sentence_id"].cast("string"))
    # Ibis types a string concatenation as a plain ``StringValue``; it is a ``Column`` at runtime.
    assert isinstance(sentence, ir.Column)
    return sentence


def unit_id(table: ir.Table, unit: str) -> ir.Column:
    """Return a string column that identifies the counted ``unit`` of each annotation row of ``table``.

    ``mention`` is the ``annotation_id``, ``sentence`` the ``sentence_key`` and ``document`` the ``document_id``.

    Raises:
        ValueError: If ``unit`` is not one of those three.
    """
    match unit:
        case "mention":
            column = table["annotation_id"].cast("string")
        case "sentence":
            return sentence_key(table)
        case "document":
            column = table["document_id"].cast("string")
        case _:
            raise ValueError(f"unknown analytics unit {unit!r}")
    assert isinstance(column, ir.Column)
    return column


def node_units(
    table: ir.Table,
    rows: Sequence[OntologyRow],
    unit: str,
    paths: Sequence[str] | None,
) -> ir.Table:
    """Return the unit table of ontology nodes: one row per node and counted ``unit`` of ``table``.

    ``rows`` are ``(node_id, path, name, mapping)`` ontology rows. An annotation counts toward the node its ``mapping``
    is mapped to and toward every ancestor of that node, where an ancestor's path is a whole-label prefix of the path
    (``ALL.Entity.Person`` is an ancestor of ``ALL.Entity.Person.Politician`` but not of ``ALL.Entity.PersonGroup``).
    When ``paths`` is given, only those nodes are kept. The node rows are joined in as an ``ibis.memtable`` on
    ``mapping``, so unmapped annotations and null mappings are dropped.

    The result has the string columns ``item`` (the node path), ``label`` (the node name) and ``unit_id`` (see
    ``unit_id``), with no duplicate rows.
    """
    names = {path: name for _, path, name, _ in rows}
    wanted = set(paths) if paths is not None else None
    pairs: set[tuple[str, str]] = set()
    for _, path, _, mapping in rows:
        if mapping is None:
            continue
        labels = path.split(".")
        for depth in range(1, len(labels) + 1):
            ancestor = ".".join(labels[:depth])
            if ancestor in names and (wanted is None or ancestor in wanted):
                pairs.add((mapping, ancestor))
    ordered = sorted(pairs)
    nodes = ibis.memtable(
        {
            "node_mapping": [mapping for mapping, _ in ordered],
            "item": [path for _, path in ordered],
            "label": [names[path] for _, path in ordered],
        },
        schema={"node_mapping": "string", "item": "string", "label": "string"},
    )
    units = table.select(mapping=table["mapping"], unit_id=unit_id(table, unit))
    joined = units.inner_join(nodes, units.mapping == nodes.node_mapping)
    return joined.select("item", "label", "unit_id").distinct()


def unit_counts(units: ir.Table, items: Sequence[tuple[str, str]] | None = None) -> ir.Table:
    """Count the rows of the unit table ``units`` (see ``node_units``) per ``item`` and ``label``.

    Without ``items``, every item of ``units`` is returned. With ``items``, given as ``(item, label)`` pairs, exactly
    those items are returned with their labels, and an item with no units has a ``count`` of 0. The result has the
    columns ``item``, ``label`` and ``count``, sorted by ``count`` descending, then ``item`` ascending.
    """
    grouped = units.group_by(["item", "label"]).aggregate(count=units.count())
    if items is not None:
        wanted = ibis.memtable(
            {"item": [item for item, _ in items], "label": [label for _, label in items]},
            schema={"item": "string", "label": "string"},
        )
        found = grouped.select(found_item="item", found_count="count")
        joined = wanted.left_join(found, wanted.item == found.found_item)
        grouped = joined.select("item", "label", count=joined.found_count.fill_null(0))
    return grouped.order_by([ibis.desc("count"), ibis.asc("item")])


def cooccurrence_cells(
    row_units: ir.Table,
    col_units: ir.Table,
    row_items: Sequence[str],
    col_items: Sequence[str],
    min_count: int,
) -> ir.Table:
    """Count the units shared by each ``row_items`` item of ``row_units`` and ``col_items`` item of ``col_units``.

    ``row_units`` and ``col_units`` are unit tables (see ``node_units``) of the same unit. ``row_items`` and
    ``col_items`` must each hold distinct items, since a repeated item would duplicate its cells. Only the listed items
    are paired, a unit counts once per cell, and only cells with ``count >= min_count`` are kept. The result has the
    columns ``row``, ``column`` and ``count``, sorted by the position of ``row`` in ``row_items``, then of ``column`` in
    ``col_items``. The positions are joined in as ``ibis.memtable`` tables.
    """
    row_positions = ibis.memtable(
        {"row": list(row_items), "row_position": list(range(len(row_items)))},
        schema={"row": "string", "row_position": "int64"},
    )
    col_positions = ibis.memtable(
        {"column": list(col_items), "col_position": list(range(len(col_items)))},
        schema={"column": "string", "col_position": "int64"},
    )
    rows = row_units.select(row=row_units["item"], unit_id=row_units["unit_id"]).distinct()
    rows = rows.inner_join(row_positions, "row")
    cols = col_units.select(column=col_units["item"], unit_id=col_units["unit_id"]).distinct()
    cols = cols.inner_join(col_positions, "column")
    pairs = rows.inner_join(cols, "unit_id")
    grouped = pairs.group_by(["row", "row_position", "column", "col_position"]).aggregate(count=pairs.count())
    return (
        grouped.filter(ibis._["count"] >= min_count)
        .order_by([ibis.asc("row_position"), ibis.asc("col_position")])
        .select("row", "column", "count")
    )


def counts(table: ir.Table, group_by: Sequence[str], limit: int) -> ir.Table:
    """Count the mentions, sentences and documents of ``table`` per ``group_by`` group.

    The result has the group columns then ``mention_count`` (rows), ``sentence_count`` (distinct ``document_id`` and
    ``sentence_id`` pairs, since a ``sentence_id`` is unique only within its document) and ``document_count``
    (distinct ``document_id`` values). It is sorted by ``mention_count`` descending, then by the group columns
    ascending in the given order with nulls last, and holds at most ``limit`` rows.
    """
    columns = list(group_by)
    sentence = sentence_key(table)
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
