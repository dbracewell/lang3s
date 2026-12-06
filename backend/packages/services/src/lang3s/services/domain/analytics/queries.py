"""Pure Ibis query builders for analytics. They return expressions and do no I/O."""

from collections.abc import Sequence

import ibis
import ibis.expr.datatypes as dt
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
    """Return a string column that identifies the counted ``unit`` of each row of ``table``.

    The rows are annotation, sentence or document rows. ``mention`` is the ``annotation_id``, so it applies only to
    annotation rows; ``sentence`` is the ``sentence_key`` and ``document`` the ``document_id``.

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


_NODE_SHOWS = frozenset({"node", "content", "node_content"})


def node_units(
    table: ir.Table,
    rows: Sequence[OntologyRow],
    unit: str,
    paths: Sequence[str] | None,
    show: str = "node",
) -> ir.Table:
    """Return the unit table of ontology nodes: one row per node and counted ``unit`` of ``table``.

    ``rows`` are ``(node_id, path, name, mapping)`` ontology rows. An annotation counts toward the node its ``mapping``
    is mapped to and toward every ancestor of that node, where an ancestor's path is a whole-label prefix of the path
    (``ALL.Entity.Person`` is an ancestor of ``ALL.Entity.Person.Politician`` but not of ``ALL.Entity.PersonGroup``).
    When ``paths`` is given, only those nodes are kept. The node rows are joined in as an ``ibis.memtable`` on
    ``mapping``, so unmapped annotations and null mappings are dropped.

    The result has the string columns ``item``, ``label`` and ``unit_id`` (see ``unit_id``), with no duplicate rows.
    ``show`` picks the item and label: ``node`` gives the node path and name, ``content`` gives the annotation
    ``value`` as both, and ``node_content`` gives ``"{path}:{value}"`` and ``"{name}: {value}"``. ``content`` and
    ``node_content`` skip annotations with a null ``value``. ``content`` keeps an annotation once if its ``mapping``
    maps to any kept node, rather than once per node.

    Raises:
        ValueError: If ``show`` is not one of those three.
    """
    if show not in _NODE_SHOWS:
        raise ValueError(f"unknown node show {show!r}")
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
    if show == "node":
        units = table.select(mapping=table["mapping"], unit_id=unit_id(table, unit))
        joined = units.inner_join(nodes, units.mapping == nodes.node_mapping)
        return joined.select("item", "label", "unit_id").distinct()
    # Only the content modes read ``value``, so ``node`` works on tables without it.
    content = table.filter(table["value"].notnull()).select(
        mapping=table["mapping"], value=table["value"].cast("string"), unit_id=unit_id(table, unit)
    )
    if show == "content":
        # A semi-join keeps each annotation once if it maps to any wanted node, instead of once per matching ancestor.
        kept = content.semi_join(nodes, content.mapping == nodes.node_mapping)
        return kept.select(item=kept["value"], label=kept["value"], unit_id=kept["unit_id"]).distinct()
    joined = content.inner_join(nodes, content.mapping == nodes.node_mapping)
    # Ibis types a column of a joined table as a plain ``Column``; all three are string columns at runtime.
    path, name, value = joined["item"], joined["label"], joined["value"]
    assert isinstance(path, ir.StringColumn) and isinstance(name, ir.StringColumn)
    assert isinstance(value, ir.StringColumn)
    item = path.concat(":", value)
    label = name.concat(": ", value)
    return joined.select(item=item, label=label, unit_id=joined["unit_id"]).distinct()


def expand_paths(rows: Sequence[OntologyRow], paths: Sequence[str]) -> list[str]:
    """Return each of ``paths`` followed by the paths of its ontology descendants in ``rows``, each path once.

    A descendant's path starts with the path plus ``.``, so labels match whole (``ALL.Entity.Person`` gives
    ``ALL.Entity.Person.Politician`` but not ``ALL.Entity.PersonGroup``). The descendants of each path are in ontology
    path order, and a path that several ``paths`` cover is listed at its first place.
    """
    ontology_paths = sorted({path for _, path, _, _ in rows})
    expanded: dict[str, None] = {}
    for path in paths:
        expanded[path] = None
        prefix = f"{path}."
        expanded.update(dict.fromkeys(p for p in ontology_paths if p.startswith(prefix)))
    return list(expanded)


def topic_units(table: ir.Table, unit: str) -> ir.Table:
    """Return the unit table of sentence topics: one row per topic and counted ``unit`` of ``table``.

    ``table`` holds sentence topic rows (``snapshots.SENTENCE_TOPIC_SCHEMA``), one per sentence and assigned topic, so
    a sentence with no topic gives no row and a sentence with several topics counts once for each. ``unit`` is
    ``sentence`` or ``document`` (see ``unit_id``).

    The result has the string columns ``item`` (the topic id), ``label`` (the topic name) and ``unit_id``, with no
    duplicate rows.
    """
    return table.select(
        item=table["topic_id"].cast("string"),
        label=table["topic_name"].cast("string"),
        unit_id=unit_id(table, unit),
    ).distinct()


@ibis.udf.scalar.builtin(name="json_extract", signature=((dt.string, dt.string), dt.json))
def _json_extract(value: ir.StringValue, path: ir.StringValue) -> ir.JSONValue:
    """DuckDB ``json_extract``: the JSON value at ``path`` of the JSON text ``value``, or null when there is none."""
    ...


@ibis.udf.scalar.builtin(name="json_type", signature=((dt.json,), dt.string))
def _json_type(value: ir.JSONValue) -> ir.StringValue:
    """DuckDB ``json_type``: ``VARCHAR``, ``BIGINT``, ``DOUBLE``, ``BOOLEAN``, ``NULL``, ``OBJECT``, ``ARRAY``, ..."""
    ...


@ibis.udf.scalar.builtin(name="json_extract_string", signature=((dt.json, dt.string), dt.string))
def _json_extract_string(value: ir.JSONValue, path: ir.StringValue) -> ir.StringValue:
    """DuckDB ``json_extract_string``: the value at ``path`` as text, with JSON strings unescaped."""
    ...


_SKIPPED_JSON_TYPES = ("NULL", "OBJECT", "ARRAY")
"""JSON types of metadata values (or array elements) that are not items."""


def _json_pointer(key: str) -> str:
    """Return the JSON pointer (RFC 6901) of the object key ``key``, which DuckDB reads as one literal key.

    Unlike a ``$.`` JSON path, a pointer gives no meaning to ``.``, ``"``, spaces, ``$`` or brackets; only ``~`` and
    ``/`` are escaped, as ``~0`` and ``~1``.
    """
    return "/" + key.replace("~", "~0").replace("/", "~1")


def metadata_units(table: ir.Table, key: str, unit: str, show: str = "value") -> ir.Table:
    """Return the unit table of a metadata ``key``: one row per item of ``metadata_json[key]`` and counted ``unit``.

    ``table`` holds annotation, sentence or document rows with a ``metadata_json`` text column, and the id columns that
    ``unit`` needs (see ``unit_id``). ``key`` is looked up as one literal object key, never as a JSON path. A string
    value is an item as is, a number or boolean is an item as its JSON text (``3``, ``2.5``, ``true``), and an array
    gives one item per element by the same rules. Null, missing and object values, and null, object and array
    elements, give no item.

    The result has the string columns ``item``, ``label`` and ``unit_id``, with no duplicate rows, so a unit counts
    once per item even when an array repeats a value. ``show`` picks only the label: ``value`` gives the item, ``key``
    gives ``key`` and ``key_value`` gives ``"{key}: {item}"``.

    Raises:
        ValueError: If ``show`` is not one of those three.
    """
    value = _json_extract(table["metadata_json"], ibis.literal(_json_pointer(key)))
    # Ibis types a UDF call and ``ifelse`` as a plain ``Value``; at runtime they are a JSON and an array value.
    assert isinstance(value, ir.JSONValue)
    elements = ibis.ifelse(_json_type(value) == "ARRAY", value.array, ibis.array([value]))
    assert isinstance(elements, ir.ArrayValue)
    units = table.select(unit_id=unit_id(table, unit), element=elements.unnest())
    units = units.filter(_json_type(units["element"]).notin(_SKIPPED_JSON_TYPES))
    item = _json_extract_string(units["element"], ibis.literal("$"))
    match show:
        case "value":
            label = item
        case "key":
            label = ibis.literal(key, type="string")
        case "key_value":
            prefix = ibis.literal(f"{key}: ", type="string")
            # Ibis types a literal as a plain ``Scalar``; it is a string scalar at runtime.
            assert isinstance(prefix, ir.StringScalar)
            label = prefix.concat(item)
        case _:
            raise ValueError(f"unknown metadata show {show!r}")
    return units.select(item=item, label=label, unit_id=units["unit_id"]).distinct()


def unit_counts(units: ir.Table, items: Sequence[tuple[str, str]] | None = None) -> ir.Table:
    """Count the rows of the unit table ``units`` (see ``node_units``) per ``item`` and ``label``.

    Every item of ``units`` is returned. With ``items``, given as ``(item, label)`` pairs, each of those items is
    returned too, with its label, and an item with no units has a ``count`` of 0. The result has the columns ``item``,
    ``label`` and ``count``, with one row per item, sorted by ``count`` descending, then ``item`` ascending.
    """
    grouped = units.group_by(["item", "label"]).aggregate(count=units.count())
    if items is not None:
        wanted = ibis.memtable(
            {"item": [item for item, _ in items], "label": [label for _, label in items]},
            schema={"item": "string", "label": "string"},
        ).distinct()
        found = grouped.select(found_item="item")
        missing = wanted.anti_join(found, wanted.item == found.found_item)
        grouped = grouped.union(missing.select("item", "label", count=ibis.literal(0, type="int64")))
    return grouped.order_by([ibis.desc("count"), ibis.asc("item")])


_VALUE_UNITS: dict[str, str] = {
    "mention_count": "mention",
    "sentence_count": "sentence",
    "document_count": "document",
}
_ANNOTATION_DISPLAYS = frozenset({"ontology_node", "ontology_node_content", "normalized_content"})
_TOPIC_VALUES = frozenset({"sentence_count", "document_count"})


def _count_series(pairs: ir.Table) -> ir.Table:
    """Count distinct units per ``display`` and sort by ``value`` descending, then ``display`` ascending."""
    grouped = pairs.group_by("display").aggregate(value=pairs.count())
    return grouped.order_by([ibis.desc("value"), ibis.asc("display")])


def annotation_series(
    table: ir.Table,
    rows: Sequence[OntologyRow],
    display: str,
    value: str,
) -> ir.Table:
    """Return ``(display, value)`` counts for mapped annotations without ontology ancestor rollup.

    ``rows`` are ``(node_id, path, name, mapping)`` ontology rows. Each annotation joins directly on ``mapping`` to
    the mapped ontology node's leaf ``name``; unmapped annotations and null mappings are excluded.
    """
    if display not in _ANNOTATION_DISPLAYS:
        raise ValueError(f"unknown annotation display {display!r}")
    unit = _VALUE_UNITS.get(value)
    if unit is None:
        raise ValueError(f"unknown annotation value {value!r}")

    ordered = sorted({(mapping, name) for _, _, name, mapping in rows if mapping is not None})
    nodes = ibis.memtable(
        {
            "node_mapping": [mapping for mapping, _ in ordered],
            "leaf": [leaf for _, leaf in ordered],
        },
        schema={"node_mapping": "string", "leaf": "string"},
    )
    if display == "ontology_node":
        units = table.select(mapping=table["mapping"], unit_id=unit_id(table, unit))
        joined = units.inner_join(nodes, units.mapping == nodes.node_mapping)
        pairs = joined.select(display=joined["leaf"], unit_id=joined["unit_id"]).distinct()
        return _count_series(pairs)

    normalized_col = table["normalized"].cast("string")
    content = table.filter(table["normalized"].notnull() & (normalized_col != "")).select(
        mapping=table["mapping"],
        normalized=normalized_col,
        unit_id=unit_id(table, unit),
    )
    if display == "normalized_content":
        kept = content.semi_join(nodes, content.mapping == nodes.node_mapping)
        pairs = kept.select(display=kept["normalized"], unit_id=kept["unit_id"]).distinct()
        return _count_series(pairs)

    joined = content.inner_join(nodes, content.mapping == nodes.node_mapping)
    leaf, normalized = joined["leaf"], joined["normalized"]
    assert isinstance(leaf, ir.StringColumn) and isinstance(normalized, ir.StringColumn)
    display_col = leaf.concat(" :: ", normalized)
    pairs = joined.select(display=display_col, unit_id=joined["unit_id"]).distinct()
    return _count_series(pairs)


def topic_series(table: ir.Table, value: str) -> ir.Table:
    """Return ``(display, value)`` counts for sentence topics grouped by ``topic_name``."""
    if value not in _TOPIC_VALUES:
        raise ValueError(f"unknown topic value {value!r}")
    unit = _VALUE_UNITS[value]
    pairs = (
        table.filter(table["topic_name"].notnull())
        .select(display=table["topic_name"].cast("string"), unit_id=unit_id(table, unit))
        .distinct()
    )
    return _count_series(pairs)


_METADATA_DISPLAYS = frozenset({"metadata_value", "metadata_name", "metadata_name_value"})
_METADATA_AGGREGATIONS = frozenset({"mean", "sum"})
_NUMERIC_JSON_TYPES = ("BIGINT", "UBIGINT", "HUGEINT", "UHUGEINT", "DOUBLE", "DECIMAL")
_VALUE_JSON_TYPES = (*_NUMERIC_JSON_TYPES, "BOOLEAN")


def _metadata_display_col(key: str, display: str, extracted: ir.StringValue) -> ir.Value:
    """Return the ``display`` expression for one metadata ``key`` and extracted string value."""
    match display:
        case "metadata_name":
            return ibis.literal(key, type="string")
        case "metadata_value":
            return extracted
        case "metadata_name_value":
            prefix = ibis.literal(f"{key} :: ", type="string")
            assert isinstance(prefix, ir.StringScalar)
            return prefix.concat(extracted)
        case _:
            raise ValueError(f"unknown metadata display {display!r}")


def _metadata_key_pairs(table: ir.Table, key: str, display: str, unit: str) -> ir.Table:
    """Extract ``(display, unit_id)`` rows for one literal metadata ``key`` using an RFC 6901 JSON pointer."""
    raw = _json_extract(table["metadata_json"], ibis.literal(_json_pointer(key)))
    assert isinstance(raw, ir.JSONValue)
    elements = ibis.ifelse(_json_type(raw) == "ARRAY", raw.array, ibis.array([raw]))
    assert isinstance(elements, ir.ArrayValue)
    units = table.select(unit_id=unit_id(table, unit), element=elements.unnest())
    units = units.filter(_json_type(units["element"]).notin(_SKIPPED_JSON_TYPES))
    extracted = _json_extract_string(units["element"], ibis.literal("$"))
    return units.select(display=_metadata_display_col(key, display, extracted), unit_id=units["unit_id"])


def metadata_count_series(table: ir.Table, keys: Sequence[str], display: str, value: str) -> ir.Table:
    """Return ``(display, value)`` distinct unit counts across metadata ``keys``, grouped by ``display``."""
    if display not in _METADATA_DISPLAYS:
        raise ValueError(f"unknown metadata display {display!r}")
    unit = _VALUE_UNITS.get(value)
    if unit is None:
        raise ValueError(f"unknown metadata count value {value!r}")
    unique_keys = list(dict.fromkeys(keys))
    if not unique_keys:
        return ibis.memtable({"display": [], "value": []}, schema={"display": "string", "value": "int64"})
    key_tables = [_metadata_key_pairs(table, key, display, unit) for key in unique_keys]
    pairs = key_tables[0].distinct() if len(key_tables) == 1 else ibis.union(*key_tables, distinct=True)
    return _count_series(pairs)


def _metadata_key_values(table: ir.Table, key: str, display: str) -> ir.Table:
    """Extract ``(display, num)`` float rows for numeric and boolean values of one literal metadata ``key``."""
    raw = _json_extract(table["metadata_json"], ibis.literal(_json_pointer(key)))
    assert isinstance(raw, ir.JSONValue)
    jt = _json_type(raw)
    extracted = _json_extract_string(raw, ibis.literal("$"))
    num = ibis.cases(
        (jt == "BOOLEAN", ibis.ifelse(extracted == "true", 1.0, 0.0)),
        (jt.isin(_NUMERIC_JSON_TYPES), extracted.try_cast("float64")),
        else_=ibis.null("float64"),
    )
    rows = table.select(display=_metadata_display_col(key, display, extracted), num=num, jt=jt)
    return rows.filter(rows["jt"].isin(_VALUE_JSON_TYPES) & rows["num"].notnull()).select("display", "num")


def metadata_value_series(table: ir.Table, keys: Sequence[str], display: str, aggregation: str = "mean") -> ir.Table:
    """Aggregate numeric and boolean metadata values across ``keys`` per ``display`` using ``mean`` or ``sum``."""
    if display not in _METADATA_DISPLAYS:
        raise ValueError(f"unknown metadata display {display!r}")
    if aggregation not in _METADATA_AGGREGATIONS:
        raise ValueError(f"unknown metadata aggregation {aggregation!r}")
    unique_keys = list(dict.fromkeys(keys))
    if not unique_keys:
        return ibis.memtable({"display": [], "value": []}, schema={"display": "string", "value": "float64"})
    key_tables = [_metadata_key_values(table, key, display) for key in unique_keys]
    combined = key_tables[0] if len(key_tables) == 1 else ibis.union(*key_tables, distinct=False)
    num_col = combined["num"]
    assert isinstance(num_col, ir.NumericColumn)
    agg = num_col.mean() if aggregation == "mean" else num_col.sum()
    grouped = combined.group_by("display").aggregate(value=agg)
    return grouped.order_by([ibis.desc("value"), ibis.asc("display")])
