"""Pure Ibis query builders for analytics. They return expressions and do no I/O."""

from collections.abc import Mapping, Sequence

import ibis
import ibis.expr.datatypes as dt
import ibis.expr.types as ir

from lang3s.services.domain.analytics.schemas import EntityCountOrderBy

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


def entity_counts(
    table: ir.Table,
    ontology: Sequence[OntologyRow],
    order_by: EntityCountOrderBy,
    *,
    kb_mentions: ir.Table | None = None,
    kb_entities: ir.Table | None = None,
) -> ir.Table:
    """Group mapped annotations by ``(leaf, content)`` or by KB entity when KB snapshot tables are provided."""
    table = with_nodes_and_leaves(table, ontology)
    if kb_mentions is not None and kb_entities is not None:
        m = kb_mentions.select(_kb_ann_id=kb_mentions["annotation_id"], kb_entity_id=kb_mentions["kb_entity_id"])
        e = kb_entities.select(
            _kb_ent_id=kb_entities["kb_entity_id"],
            canonical_name=kb_entities["canonical_name"],
        )
        joined = table.inner_join(m, table["annotation_id"] == m["_kb_ann_id"]).inner_join(
            e, m["kb_entity_id"] == e["_kb_ent_id"]
        )
        with_sentence = joined.mutate(_sentence_key=sentence_key(joined))
        return (
            with_sentence.group_by(["kb_entity_id", "canonical_name", "leaf"])
            .aggregate(
                mention_count=with_sentence["annotation_id"].nunique(),
                sentence_count=with_sentence["_sentence_key"].nunique(),
                document_count=with_sentence["document_id"].nunique(),
            )
            .rename({"normalized": "canonical_name"})
            .mutate(mentions_per_document=lambda t: t["mention_count"] / t["document_count"])
            .order_by([ibis.desc(order_by), ibis.asc("normalized"), ibis.asc("leaf")])
        )

    content_col = table["normalized"].cast("string")
    filtered = table.filter(table["normalized"].notnull() & (content_col != ""))
    with_sentence = filtered.mutate(_sentence_key=sentence_key(filtered))
    return (
        with_sentence.group_by(["leaf", "normalized"])
        .aggregate(
            mention_count=with_sentence["annotation_id"].nunique(),
            sentence_count=with_sentence["_sentence_key"].nunique(),
            document_count=with_sentence["document_id"].nunique(),
        )
        .mutate(mentions_per_document=lambda t: t["mention_count"] / t["document_count"])
        .order_by([ibis.desc(order_by), ibis.asc("normalized"), ibis.asc("leaf")])
    )


def entity_cooccurrence(
    table: ir.Table,
    ontology: Sequence[OntologyRow],
    min_npmi: float = 0.2,
    *,
    kb_mentions: ir.Table | None = None,
    kb_entities: ir.Table | None = None,
) -> ir.Table:
    """Return co-occurrence counts and association stats for mapped entities in the same sentence."""
    _ = ibis._
    table = with_nodes_and_leaves(table, ontology)
    scope = ["document_id", "sentence_id"]
    if kb_mentions is not None and kb_entities is not None:
        m = kb_mentions.select(_kb_ann_id=kb_mentions["annotation_id"], kb_entity_id=kb_mentions["kb_entity_id"])
        e = kb_entities.select(
            _kb_ent_id=kb_entities["kb_entity_id"],
            canonical_name=kb_entities["canonical_name"],
        )
        joined = table.inner_join(m, table["annotation_id"] == m["_kb_ann_id"]).inner_join(
            e, m["kb_entity_id"] == e["_kb_ent_id"]
        )
        entities = joined.select(*scope, value=joined["leaf"], term=joined["canonical_name"]).distinct()
    else:
        content_col = table["normalized"].cast("string")
        entities = (
            table.filter(table["normalized"].notnull() & (content_col != ""))
            .select(*scope, value=_.leaf, term=_.normalized)
            .distinct()
        )

    term_df = entities.group_by(["term", "value"]).aggregate(df=_.count()).filter(_.df > 10)

    # Prune rare terms before the self-join to cut DuckDB join work
    frequent_entities = entities.semi_join(term_df, ["term", "value"])

    a = frequent_entities.view()
    b = frequent_entities.view()

    pairs = (
        a.join(b, scope)
        .filter(a.term < b.term)
        .group_by(term_a=a.term, value_a=a.value, term_b=b.term, value_b=b.value)
        .aggregate(cooc_count=_.count())
        .filter(_.cooc_count > 5)
    )

    n_scopes = int(entities.select(*scope).distinct().count().execute())
    if n_scopes == 0:
        return pairs.limit(0)

    df_a = term_df.select(term_a="term", value_a="value", df_a="df")
    df_b = term_df.select(term_b="term", value_b="value", df_b="df")

    n_scopes_lit = ibis.literal(float(n_scopes))
    cooc_f = _.cooc_count.cast("float64")
    df_sum_f = (_.df_a + _.df_b).cast("float64")

    stats = (
        pairs.join(df_a, ["term_a", "value_a"])
        .join(df_b, ["term_b", "value_b"])
        .mutate(
            n_scopes=ibis.literal(n_scopes),
            expected=(_.df_a.cast("float64") * _.df_b.cast("float64")) / n_scopes_lit,
        )
        .mutate(
            pmi=(cooc_f / _.expected).log2(),
            dice=(2.0 * cooc_f) / df_sum_f,
            jaccard=cooc_f / (df_sum_f - cooc_f),
        )
        .mutate(
            npmi=_.pmi / (-(cooc_f / n_scopes_lit).log2()),
        )
        .filter(_.npmi >= min_npmi)
        .order_by(ibis.desc("cooc_count"))
    )
    return stats


def with_nodes_and_leaves(table: ir.Table, ontology: Sequence[OntologyRow]) -> ir.Table:
    """Return ``table`` with a ``node`` column of the ontology node name for each row's
    ``mapping``, and a ``leaf`` column of the leaf name of that node.

    Rows with null or unmapped ``mapping`` are excluded.
    """
    ordered = sorted({(mapping, name) for _, _, name, mapping in ontology if mapping is not None})
    nodes = ibis.memtable(
        {
            "node_mapping": [mapping for mapping, _ in ordered],
            "leaf": [leaf for _, leaf in ordered],
        },
        schema={"node_mapping": "string", "leaf": "string"},
    )
    joined = table.inner_join(nodes, table["mapping"] == nodes["node_mapping"])
    return joined.select(table, node=joined["node_mapping"], leaf=joined["leaf"])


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


_UNIT_ID_COLUMNS: dict[str, list[str]] = {
    "mention": ["annotation_id"],
    "sentence": ["document_id", "sentence_id"],
    "document": ["document_id"],
}
"""The columns that make up each unit's id."""


def distinct_unit_count(tables: Sequence[ir.Table], unit: str) -> ir.IntegerScalar:
    """Count the distinct ``unit`` ids (see ``unit_id``) over all ``tables`` together. Rows with a null id are skipped.

    ``tables`` must not be empty.
    """
    parts = [t.drop_null(_UNIT_ID_COLUMNS[unit]).select(unit=lambda t: unit_id(t, unit)) for t in tables]
    return ibis.union(*parts)["unit"].nunique()


def mentions_with_mapping(table: ir.Table, mappings: Sequence[str]) -> ir.Table:
    """Return the annotation rows whose ``mapping`` is one of ``mappings``; no rows when ``mappings`` is empty."""
    return table.filter(table["mapping"].isin(mappings) if mappings else ibis.literal(False))


def event_mentions(table: ir.Table) -> ir.Table:
    """Return the annotation rows of type ``event``, whether or not they are mapped to the ontology."""
    return table.filter(table["type"] == "event")


def mention_counts_by_path(table: ir.Table, mappings: Mapping[str, str]) -> ir.Table:
    """Return ``(path, mention_count)`` of the ontology nodes that annotations are mapped to directly.

    ``mappings`` holds the node path of each mapping. Annotations with another or no ``mapping``, or without an
    ``annotation_id``, are left out.
    """
    nodes = ibis.memtable(
        {"node_mapping": list(mappings.keys()), "path": list(mappings.values())},
        schema={"node_mapping": "string", "path": "string"},
    )
    mentions = table.drop_null(_UNIT_ID_COLUMNS["mention"])
    joined = mentions.inner_join(nodes, mentions["mapping"] == nodes["node_mapping"])
    return joined.group_by("path").aggregate(mention_count=joined["annotation_id"].nunique())


def kb_linked_mentions(table: ir.Table, kb_mentions: ir.Table) -> ir.Table:
    """Return the annotation rows that have a KB entity, without repeating a row that has several links."""
    return table.semi_join(kb_mentions.filter(kb_mentions["kb_entity_id"].notnull()), "annotation_id")


def kb_entity_count(kb_entities: ir.Table) -> ir.IntegerScalar:
    """Count the distinct KB entities."""
    return kb_entities["kb_entity_id"].nunique()


def most_mentioned_kb_entities(kb_mentions: ir.Table, kb_entities: ir.Table, limit: int) -> ir.Table:
    """Return the ``limit`` KB entities with the most distinct mentions, most first and then by lowest id.

    Entities without mentions, and mentions of entities that are not in ``kb_entities``, are left out.
    """
    mentions = kb_mentions.drop_null(_UNIT_ID_COLUMNS["mention"])
    counts = mentions.group_by("kb_entity_id").aggregate(mention_count=mentions["annotation_id"].nunique())
    return (
        kb_entities.inner_join(counts, "kb_entity_id")
        .order_by([ibis.desc("mention_count"), ibis.asc("kb_entity_id")])
        .limit(limit)
    )


def _kb_entity_sentences(kb_mentions: ir.Table, entity_ids: Sequence[int]) -> ir.Table:
    """Return one ``(kb_entity_id, sentence)`` row per sentence that mentions one of ``entity_ids``, however often."""
    mentions = kb_mentions.filter(kb_mentions["kb_entity_id"].isin(entity_ids)).drop_null(_UNIT_ID_COLUMNS["sentence"])
    return mentions.select(kb_entity_id=mentions["kb_entity_id"], sentence=sentence_key(mentions)).distinct()


def kb_entity_pairs(kb_mentions: ir.Table, entity_ids: Sequence[int], min_shared: int, limit: int) -> ir.Table:
    """Return the ``limit`` pairs of ``entity_ids`` that share the most sentences, and at least ``min_shared``.

    Each ``(source, target, shared_sentence_count)`` row has the lower id as ``source``. Most shared sentences come
    first, then the lowest ids. ``entity_ids`` must not be empty.
    """
    entities = _kb_entity_sentences(kb_mentions, entity_ids)
    a, b = entities.view(), entities.view()
    pairs = a.join(b, [a["sentence"] == b["sentence"], a["kb_entity_id"] < b["kb_entity_id"]]).select(
        source=a["kb_entity_id"], target=b["kb_entity_id"]
    )
    counts = pairs.group_by(["source", "target"]).aggregate(shared_sentence_count=pairs.count())
    return (
        counts.filter(ibis._["shared_sentence_count"] >= min_shared)
        .order_by([ibis.desc("shared_sentence_count"), ibis.asc("source"), ibis.asc("target")])
        .limit(limit)
    )


def topic_entity_counts(
    sentence_topics: ir.Table, kb_mentions: ir.Table, topics: Sequence[str], entity_ids: Sequence[int]
) -> ir.Table:
    """Return how many sentences have each of ``topics`` and mention each of ``entity_ids``.

    There is a ``(topic, kb_id, sentence_count)`` row per pair that shares a sentence, most sentences first and then by
    topic and id. ``topics`` are topic names. Neither sequence may be empty.
    """
    assigned = sentence_topics.filter(sentence_topics["topic_name"].isin(topics)).drop_null(
        _UNIT_ID_COLUMNS["sentence"]
    )
    # Several topics may have the same name, and count as one.
    named = assigned.select(topic=assigned["topic_name"], sentence=sentence_key(assigned)).distinct()
    pairs = named.inner_join(_kb_entity_sentences(kb_mentions, entity_ids), "sentence")
    counts = pairs.group_by(["topic", pairs["kb_entity_id"].name("kb_id")]).aggregate(sentence_count=pairs.count())
    return counts.order_by([ibis.desc("sentence_count"), ibis.asc("topic"), ibis.asc("kb_id")])
