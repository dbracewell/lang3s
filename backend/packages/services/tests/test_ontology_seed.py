"""Story 009-ontology-seed: ``db:push`` (and ``db:seed``) load the entity and verb ontologies into Postgres.

Interface under test (human-approved design):

- ``lang3s.services.domain.ontology.seed``:
  - ``OntologySeedError(ValueError)``: its message names the offending node.
  - ``SeedResult``: a frozen dataclass with ``nodes_inserted`` and ``mappings_inserted``.
  - ``seed_ontology(conn, ontology=None) -> SeedResult``: ``ontology`` defaults to ``json_ontology_provider()``
    (patch point ``lang3s.services.domain.ontology.seed.json_ontology_provider``). It validates the whole tree before
    running any SQL, reads the existing ``ontology`` and ``annotation_ontology_mappings`` rows with Core ``select``,
    then inserts only missing nodes (parents first, ``RETURNING id``) and missing non-empty mappings. It never updates,
    deletes, commits, rolls back or begins a transaction.
- ``lang3s.services.db.push(conn)`` calls ``seed_ontology(conn)`` after the partitions (patch point
  ``lang3s.services.db.seed_ontology``).
- ``lang3s.services.db.main(["seed-ontology"])`` runs only ``seed_ontology(conn)`` inside one ``engine.begin()``.

The database is a ``FakeConnection``: a sync connection with the real PostgreSQL dialect that keeps the two ontology
tables in memory. It interprets compiled SQLAlchemy Core statements (selects with simple ``=``/``IN`` filters, inserts
with optional ``RETURNING``), enforces the unique and foreign keys, and records every statement. No database is needed.
"""

import dataclasses
import importlib
import json
import logging
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import BindParameter, Column, insert
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine.result import IteratorResult, SimpleResultMetaData
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql import operators
from sqlalchemy.sql.elements import BinaryExpression, BooleanClauseList, Label
from sqlalchemy_utils import Ltree

from lang3s.nlp.ontology.core import Ontology, OntologyEntry, OntologyMapping, OntologyProperty
from lang3s.nlp.ontology.json_provider import json_ontology_provider
from lang3s.services.common.base_model import Base
from lang3s.services.domain.ontology.models import AnnotationOntologyMappingModel, OntologyModel
from lang3s.services.domain.ontology.repository import _build_schema  # pyright: ignore[reportPrivateUsage]

ONTOLOGY = "ontology"
MAPPINGS = "annotation_ontology_mappings"
JSON_NODE_COUNT = 108  # 107 nodes in the two JSON files, plus the ALL root
LTREE_PATH = re.compile(r"^ALL(\.[A-Za-z0-9_]+)*$")

SECRET_PASSWORD = "Sup3r-S3cret-Pa55"
FAKE_DB_URL = f"postgresql://lang3s_admin:{SECRET_PASSWORD}@db.leak-check.internal:6543/lang3s_seed_db"
URL_FRAGMENTS = (FAKE_DB_URL, SECRET_PASSWORD, "db.leak-check.internal", "lang3s_admin")


def _seed() -> ModuleType:
    """Import the module under test inside each test, so each one fails on its own while it doesn't exist."""
    return importlib.import_module("lang3s.services.domain.ontology.seed")


def _db() -> ModuleType:
    return importlib.import_module("lang3s.services.db")


# --------------------------------------------------------------------------------------------------------------------
# The fake database
# --------------------------------------------------------------------------------------------------------------------


class FakeConnection:
    """An in-memory stand-in for a sync ``Connection`` holding the ``ontology`` and mapping tables."""

    def __init__(self) -> None:
        self.dialect = postgresql.dialect()
        self.tables: dict[str, list[dict[str, Any]]] = {ONTOLOGY: [], MAPPINGS: []}
        self.next_id: dict[str, int] = {ONTOLOGY: 1, MAPPINGS: 1}
        self.statements: list[tuple[str, str]] = []  # (kind, table or SQL text)
        self.transaction_calls: list[str] = []

    # -- helpers for tests ------------------------------------------------------------------------------------------

    def add_node(
        self,
        name: str,
        path: str,
        parent_id: int | None,
        description: str | None = "",
        color: str = "RED",
        properties: dict[str, Any] | None = None,
        id: int | None = None,
    ) -> int:
        row_id = self._take_id(ONTOLOGY, id)
        self.tables[ONTOLOGY].append(
            {
                "id": row_id,
                "name": name,
                "parent_id": parent_id,
                "description": description,
                "color": color,
                "path": path,
                "properties": properties or {},
            }
        )
        return row_id

    def add_mapping(self, ontology_id: int, mapping: str) -> int:
        row_id = self._take_id(MAPPINGS, None)
        self.tables[MAPPINGS].append({"id": row_id, "mapping": mapping, "ontology_id": ontology_id})
        return row_id

    def node(self, name: str) -> dict[str, Any]:
        rows = [r for r in self.tables[ONTOLOGY] if r["name"] == name]
        assert len(rows) == 1, f"expected one ontology row named {name!r}, found {len(rows)}"
        return rows[0]

    def node_by_id(self, row_id: int | None) -> dict[str, Any]:
        rows = [r for r in self.tables[ONTOLOGY] if r["id"] == row_id]
        assert len(rows) == 1, f"no ontology row with id {row_id!r}"
        return rows[0]

    def mapping_pairs(self) -> list[tuple[str, str]]:
        """(node name, mapping) for every mapping row."""
        return [(self.node_by_id(m["ontology_id"])["name"], m["mapping"]) for m in self.tables[MAPPINGS]]

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.statements]

    def inserts(self) -> list[tuple[str, str]]:
        return [s for s in self.statements if s[0] == "insert"]

    # -- Connection API -----------------------------------------------------------------------------------------------

    def execute(self, statement: Any, parameters: Any = None, *args: Any, **kwargs: Any) -> Any:
        if getattr(statement, "is_update", False) or getattr(statement, "is_delete", False):
            self.statements.append(("update" if statement.is_update else "delete", statement.table.name))
            raise AssertionError(f"the seed must never update or delete rows: {statement}")
        if getattr(statement, "is_insert", False):
            return self._insert(statement, parameters)
        if getattr(statement, "is_select", False):
            return self._select(statement)
        sql = " ".join(str(statement).split())
        self.statements.append(("text", sql))
        if re.match(r"\s*(UPDATE|DELETE|TRUNCATE|DROP)\b", sql, re.I):
            raise AssertionError(f"the seed must never update or delete rows: {sql}")
        return self._result([], [])

    def exec_driver_sql(self, statement: str, *args: Any, **kwargs: Any) -> Any:
        self.statements.append(("driver_sql", statement))
        raise AssertionError(f"the seed should use the SQLAlchemy expression API, not raw SQL: {statement}")

    def commit(self) -> None:
        self.transaction_calls.append("commit")

    def rollback(self) -> None:
        self.transaction_calls.append("rollback")

    def begin(self) -> None:
        self.transaction_calls.append("begin")

    def begin_nested(self) -> None:
        self.transaction_calls.append("begin_nested")

    # -- internals ----------------------------------------------------------------------------------------------------

    def _take_id(self, table: str, wanted: int | None) -> int:
        row_id = self.next_id[table] if wanted is None else wanted
        self.next_id[table] = max(self.next_id[table], row_id + 1)
        return row_id

    @staticmethod
    def _result(keys: list[str], rows: Iterable[tuple[Any, ...]]) -> Any:
        return IteratorResult(SimpleResultMetaData(keys), iter(list(rows)))

    @staticmethod
    def _out(column: str, value: Any) -> Any:
        """What psycopg plus LtreeType would hand back for a stored value."""
        if column == "path" and value is not None:
            return Ltree(str(value))
        return value

    def _select(self, statement: Any) -> Any:
        froms = statement.get_final_froms()
        names = [getattr(f, "name", None) for f in froms]
        if len(froms) != 1 or names[0] not in self.tables:
            raise NotImplementedError(f"FakeConnection only selects from one ontology table: {statement}")
        table = names[0]
        self.statements.append(("select", table))
        columns: list[str] = []
        for selected in statement.selected_columns:
            source = selected.element if isinstance(selected, Label) else selected
            if not isinstance(source, Column) or source.table.name != table:
                raise NotImplementedError(f"FakeConnection only selects plain columns: {statement}")
            columns.append(source.name)
        keys = [selected.name for selected in statement.selected_columns]
        rows = [r for r in self.tables[table] if self._matches(r, statement.whereclause)]
        return self._result(keys, [tuple(self._out(c, r[c]) for c in columns) for r in rows])

    def _matches(self, row: dict[str, Any], clause: Any) -> bool:
        if clause is None:
            return True
        if isinstance(clause, BooleanClauseList) and clause.operator is operators.and_:
            return all(self._matches(row, c) for c in clause.clauses)
        if isinstance(clause, BinaryExpression) and isinstance(clause.left, Column):
            right = clause.right
            if isinstance(right, BindParameter):
                value = right.effective_value
                if clause.operator is operators.eq:
                    return row[clause.left.name] == value
                if clause.operator is operators.in_op:
                    return row[clause.left.name] in list(value or [])
        raise NotImplementedError(f"FakeConnection only filters with = and IN joined by AND: {clause}")

    def _insert(self, statement: Any, parameters: Any) -> Any:
        table = statement.table.name
        if table not in self.tables:
            raise NotImplementedError(f"FakeConnection only inserts into the ontology tables: {statement}")
        self.statements.append(("insert", table))
        if isinstance(parameters, list):
            param_sets: list[dict[str, Any]] = [dict(p) for p in parameters]
        elif isinstance(parameters, dict):
            param_sets = [dict(parameters)]
        else:
            param_sets = [{}]
        columns = [c.name for c in statement.table.columns]
        new_rows: list[dict[str, Any]] = []
        for given in param_sets:
            compiled = statement.compile(dialect=self.dialect, column_keys=list(given) or None)
            params = dict(compiled.params)
            multi = sorted({int(m[1]) for k in params if (m := re.search(r"_m(\d+)$", k))})
            if multi:
                rows_values = [
                    {c: params[f"{c}_m{i}"] for c in columns if f"{c}_m{i}" in params} | given for i in multi
                ]
            else:
                rows_values = [{c: params[c] for c in columns if c in params} | given]
            new_rows.extend(rows_values)
        do_nothing = "DO NOTHING" in str(getattr(statement, "_post_values_clause", "") or "").upper()
        base = statement.compile(dialect=self.dialect)
        returning = [c.name for c in (getattr(base, "effective_returning", None) or base.returning or [])]
        returned: list[tuple[Any, ...]] = []
        for values in new_rows:
            row = self._complete(table, values)
            if self._violates(table, row):
                if do_nothing:
                    continue
                raise IntegrityError(str(statement), {}, Exception(f"duplicate key in {table}"))
            self._check_foreign_keys(table, row)
            row["id"] = self._take_id(table, row.get("id"))
            self.tables[table].append(row)
            returned.append(tuple(self._out(c, row[c]) for c in returning))
        return self._result(returning, returned)

    def _complete(self, table: str, values: dict[str, Any]) -> dict[str, Any]:
        if table == ONTOLOGY:
            if "properties" in values and values["properties"] is None:
                # NOT NULL column: the {} server default applies only when the column is left out of the INSERT.
                raise IntegrityError("insert", {}, Exception("ontology.properties is NOT NULL"))
            row = {"id": None, "parent_id": None, "description": None, "properties": {}, **values}
            if row.get("path") is not None:
                # The real LtreeType bind processor: it reads ``value.path``, so a plain str raises AttributeError,
                # as it would with SQLAlchemy and Postgres.
                process = OntologyModel.__table__.c.path.type.bind_processor(self.dialect)
                row["path"] = process(row["path"]) if process is not None else row["path"]
            for required in ("name", "color", "path"):
                if row.get(required) is None:
                    raise IntegrityError("insert", {}, Exception(f"ontology.{required} is NOT NULL"))
            return row
        row = {"id": None, **values}
        for required in ("mapping", "ontology_id"):
            if row.get(required) is None:
                raise IntegrityError("insert", {}, Exception(f"{table}.{required} is NOT NULL"))
        return row

    def _violates(self, table: str, row: dict[str, Any]) -> bool:
        if table == ONTOLOGY:
            return any(r["name"] == row["name"] for r in self.tables[ONTOLOGY])
        return any(
            r["mapping"] == row["mapping"] and r["ontology_id"] == row["ontology_id"] for r in self.tables[MAPPINGS]
        )

    def _check_foreign_keys(self, table: str, row: dict[str, Any]) -> None:
        ids = {r["id"] for r in self.tables[ONTOLOGY]}
        key = "parent_id" if table == ONTOLOGY else "ontology_id"
        if row[key] is not None and row[key] not in ids:
            raise IntegrityError("insert", {}, Exception(f"{table}.{key} references a missing ontology row"))


# --------------------------------------------------------------------------------------------------------------------
# Ontology builders and expectations
# --------------------------------------------------------------------------------------------------------------------


def _walk(root: OntologyEntry) -> list[tuple[OntologyEntry, OntologyEntry | None]]:
    """Every (node, tree parent) pair, root first, by walking the children (not the collapsing name index)."""
    out: list[tuple[OntologyEntry, OntologyEntry | None]] = []
    stack: list[tuple[OntologyEntry, OntologyEntry | None]] = [(root, None)]
    while stack:
        node, parent = stack.pop()
        out.append((node, parent))
        stack.extend((child, node) for child in reversed(node.children))
    return out


def _non_empty_mappings(node: OntologyEntry) -> list[str]:
    return [m.mapping for m in node.mappings if m.mapping.strip()]


def _own_properties(node: OntologyEntry) -> dict[str, OntologyProperty]:
    """The node's own properties: not the inherited ones, whose ``definedBy`` is an ancestor's path."""
    return {k: v for k, v in node.properties.items() if v.definedBy in (None, node.path)}


def _assert_properties_match(stored: Any, node: OntologyEntry) -> None:
    assert isinstance(stored, dict), f"{node.name}: properties should be stored as a dict, got {stored!r}"
    json.dumps(stored)  # JSON-compatible, as JSONB needs
    own = _own_properties(node)
    assert set(stored) == set(own), f"{node.name}: stored properties {sorted(stored)} != own {sorted(own)}"
    for key, prop in own.items():
        # definedBy is derived from the tree when the ontology is rebuilt, so it is never stored.
        assert "definedBy" not in stored[key], f"{node.name}.{key}: definedBy should not be stored: {stored[key]!r}"
        expected = prop.model_dump(mode="json", exclude_none=True, exclude={"definedBy"})
        assert stored[key] == expected, (node.name, key, stored[key])


class Tree:
    """Builds an ``Ontology`` from (name, parent name, mappings, properties) specs with consistent ids."""

    def __init__(self) -> None:
        self.root = OntologyEntry.root(name="ALL")
        self.root.id = 0
        self.by_name: dict[str, OntologyEntry] = {"ALL": self.root}
        self.next_id = 1

    def add(
        self,
        name: str,
        parent: str = "ALL",
        mappings: list[str] | list[OntologyMapping] | None = None,
        properties: dict[str, OntologyProperty] | None = None,
        description: str | None = None,
        color: str = "BLUE",
        parent_id: int | None = None,
    ) -> OntologyEntry:
        parent_node = self.by_name[parent]
        node = OntologyEntry(
            id=self.next_id,
            name=name,
            path=f"{parent_node.path}.{name}",
            description=description if description is not None else f"{name} description",
            color=color,
            parent_id=parent_node.id if parent_id is None else parent_id,
            mappings=mappings or [],  # pyright: ignore[reportArgumentType]
            properties=properties or {},
        )
        self.next_id += 1
        parent_node.children.append(node)
        node.parent_node = parent_node
        self.by_name[name] = node
        return node

    def build(self) -> Ontology:
        return Ontology(root=self.root)


def _small_ontology() -> Ontology:
    tree = Tree()
    tree.add("Entity", mappings=["entity"])
    tree.add("Person", parent="Entity", mappings=["entity:per", "per"])
    tree.add("Place", parent="Entity", mappings=["entity:loc"])
    tree.add("Event")
    return tree.build()


def _seeded_json() -> tuple[FakeConnection, Any, Ontology]:
    """An empty fake database seeded once with a fresh ``json_ontology_provider()`` ontology.

    A helper rather than a fixture, so a missing seed module fails each test instead of erroring in setup."""
    conn = FakeConnection()
    ontology = json_ontology_provider()
    result = _seed().seed_ontology(conn, ontology)
    return conn, result, ontology


# --------------------------------------------------------------------------------------------------------------------
# Interface
# --------------------------------------------------------------------------------------------------------------------


def test_c5_ontology_seed_error_is_a_value_error():
    """criterion 5 (interface): OntologySeedError is a ValueError."""
    assert issubclass(_seed().OntologySeedError, ValueError)


def test_c1_seed_result_is_a_frozen_dataclass_with_both_counts():
    """criterion 1 (interface): SeedResult(nodes_inserted, mappings_inserted) is a frozen dataclass."""
    seed_result: Any = _seed().SeedResult
    assert dataclasses.is_dataclass(seed_result)
    assert [f.name for f in dataclasses.fields(seed_result)] == ["nodes_inserted", "mappings_inserted"]
    result = _seed().SeedResult(nodes_inserted=1, mappings_inserted=2)
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.nodes_inserted = 3


# --------------------------------------------------------------------------------------------------------------------
# Criterion 1: each node becomes one ontology row, each non-empty mapping one mapping row; push runs the load
# --------------------------------------------------------------------------------------------------------------------


def test_c1_seed_inserts_one_row_per_json_node_including_all():
    """criterion 1: every node of json_ontology_provider(), including the ALL root, becomes exactly one row."""
    conn, _, ontology = _seeded_json()
    names = [row["name"] for row in conn.tables[ONTOLOGY]]
    assert len(names) == len(set(names)), "a node was inserted more than once"
    assert sorted(names) == sorted(node.name for node, _ in _walk(ontology.root))
    assert "ALL" in names


def test_c1_seed_row_fields_match_the_json_node():
    """criterion 1: each row carries the node's name, description, color and its own properties."""
    conn, _, ontology = _seeded_json()
    for node, _ in _walk(ontology.root):
        row = conn.node(node.name)
        assert row["description"] == node.description, node.name
        assert row["color"] == node.color, node.name
        _assert_properties_match(row["properties"], node)


def test_c1_seed_root_row_has_no_parent_and_path_all():
    """criterion 1: the ALL root has parent_id NULL and path ``ALL``."""
    conn, _, _ = _seeded_json()
    root = conn.node("ALL")
    assert root["parent_id"] is None
    assert str(root["path"]) == "ALL"


def test_c1_seed_paths_are_ltree_paths_from_all():
    """criterion 1: each path is the node's ltree path from ALL, equal to the JSON path on an empty database."""
    conn, _, ontology = _seeded_json()
    for node, _ in _walk(ontology.root):
        path = str(conn.node(node.name)["path"])
        assert LTREE_PATH.match(path), f"{node.name}: {path!r} is not an ltree path from ALL"
        assert path == node.path, node.name


def test_c1_seed_path_extends_the_parent_rows_path():
    """criterion 1: every non-root row's path is its parent row's path plus its own name."""
    conn, _, _ = _seeded_json()
    for row in conn.tables[ONTOLOGY]:
        if row["parent_id"] is None:
            continue
        parent = conn.node_by_id(row["parent_id"])
        assert str(row["path"]) == f"{parent['path']}.{row['name']}", row["name"]


def test_c1_seed_inserts_one_mapping_row_per_non_empty_mapping():
    """criterion 1: each non-empty mapping becomes one annotation_ontology_mappings row on its node's row."""
    conn, _, ontology = _seeded_json()
    expected = sorted((node.name, m) for node, _ in _walk(ontology.root) for m in _non_empty_mappings(node))
    assert expected, "the JSON ontology should have mappings"
    assert sorted(conn.mapping_pairs()) == expected


def test_c1_seed_reports_what_it_inserted():
    """criterion 1: the SeedResult counts match the rows the load inserted."""
    conn, result, _ = _seeded_json()
    assert result == _seed().SeedResult(
        nodes_inserted=len(conn.tables[ONTOLOGY]), mappings_inserted=len(conn.tables[MAPPINGS])
    )
    assert result.nodes_inserted == JSON_NODE_COUNT


def test_c1_seed_stores_only_a_nodes_own_properties_not_inherited_ones():
    """criterion 1: a node's row holds its own properties; ones inherited from an ancestor stay on the ancestor."""
    tree = Tree()
    tree.add(
        "Parent",
        properties={"shared": OntologyProperty(value=True, dataType="boolean", inherit=True)},
    )
    tree.add(
        "Child",
        parent="Parent",
        properties={
            "local": OntologyProperty(value="x", dataType="string"),
            "passed_on": OntologyProperty(value=3, dataType="number", inherit=True, display=True),
        },
    )
    tree.add("Grandchild", parent="Child")
    ontology = tree.build()
    assert "shared" in ontology["Grandchild"].properties  # sanity: Ontology propagates inherited properties

    conn = FakeConnection()
    _seed().seed_ontology(conn, ontology)
    assert set(conn.node("Parent")["properties"]) == {"shared"}
    assert set(conn.node("Child")["properties"]) == {"local", "passed_on"}
    assert conn.node("Grandchild")["properties"] == {}
    for name in ("Parent", "Child", "Grandchild"):
        _assert_properties_match(conn.node(name)["properties"], ontology[name])


def test_c1_seed_defaults_to_the_json_ontology_provider(monkeypatch: pytest.MonkeyPatch):
    """criterion 1: seed_ontology(conn) with no ontology loads json_ontology_provider()."""
    seed = _seed()
    provider = MagicMock(name="json_ontology_provider", side_effect=_small_ontology)
    monkeypatch.setattr(seed, "json_ontology_provider", provider)
    conn = FakeConnection()
    seed.seed_ontology(conn)
    provider.assert_called_once_with()
    assert sorted(r["name"] for r in conn.tables[ONTOLOGY]) == ["ALL", "Entity", "Event", "Person", "Place"]


def test_c1_seed_reads_and_inserts_through_core_statements_without_touching_the_transaction():
    """criterion 1: the load selects the existing rows and inserts with Core statements, never UPDATE or DELETE, and
    never commits, rolls back or begins a transaction of its own."""
    conn = FakeConnection()
    _seed().seed_ontology(conn, _small_ontology())
    kinds = set(conn.kinds())
    assert "select" in kinds and "insert" in kinds, conn.statements
    assert kinds <= {"select", "insert"}, conn.statements
    assert conn.transaction_calls == []


class PushRecorder:
    """A fake connection whose statements, create_all calls and seed_ontology calls share one ordered log."""

    def __init__(self) -> None:
        self.conn = FakeConnection()
        self.log: list[str] = []
        self.seed_calls: list[tuple[Any, ...]] = []
        original_execute = self.conn.execute

        def execute(statement: Any, *args: Any, **kwargs: Any) -> Any:
            sql = " ".join(str(statement).split())
            self.log.append("partition" if "PARTITION OF" in sql.upper() else "sql")
            return original_execute(statement, *args, **kwargs)

        self.conn.execute = execute  # pyright: ignore[reportAttributeAccessIssue]

    def fake_create_all(self, *args: Any, **kwargs: Any) -> None:
        self.log.append("create_all")

    def fake_seed(self, *args: Any, **kwargs: Any) -> Any:
        self.seed_calls.append(args)
        self.log.append("seed")
        return _seed().SeedResult(nodes_inserted=0, mappings_inserted=0)


def test_c1_push_seeds_the_ontology_after_the_partitions_on_the_same_connection(monkeypatch: pytest.MonkeyPatch):
    """criterion 1: push calls seed_ontology(conn) once, on its own connection, after the text annotation partitions."""
    db = _db()
    rec = PushRecorder()
    monkeypatch.setattr(Base.metadata, "create_all", rec.fake_create_all)
    monkeypatch.setattr(db, "seed_ontology", rec.fake_seed)
    db.push(rec.conn)
    assert len(rec.seed_calls) == 1, rec.log
    assert rec.seed_calls[0][0] is rec.conn
    partitions = [i for i, kind in enumerate(rec.log) if kind == "partition"]
    assert len(partitions) == 10, rec.log
    seed_at = rec.log.index("seed")
    assert seed_at > max(partitions), rec.log
    assert seed_at > rec.log.index("create_all"), rec.log


def test_c1_push_loads_the_json_ontology_into_the_database(monkeypatch: pytest.MonkeyPatch):
    """criterion 1: with the real seed, push leaves one ontology row per JSON node and the non-empty mappings."""
    db = _db()
    monkeypatch.setattr(Base.metadata, "create_all", lambda *a, **k: None)
    conn = FakeConnection()
    db.push(conn)
    assert len(conn.tables[ONTOLOGY]) == JSON_NODE_COUNT
    assert conn.tables[MAPPINGS], "push loaded no mappings"
    assert conn.transaction_calls == []


# --------------------------------------------------------------------------------------------------------------------
# Criterion 2: empty database gets every node with the JSON parent; empty mappings are skipped
# --------------------------------------------------------------------------------------------------------------------


def test_c2_empty_database_gets_all_json_nodes():
    """criterion 2: on an empty database every node from both files (107, plus ALL) is inserted."""
    conn, _, ontology = _seeded_json()
    assert len(_walk(ontology.root)) == JSON_NODE_COUNT  # guard: the JSON files still have this many nodes
    assert len(conn.tables[ONTOLOGY]) == JSON_NODE_COUNT


@pytest.mark.parametrize("top_level", ["Entity", "Event", "Process", "Relation", "State"])
def test_c2_both_json_files_are_loaded(top_level: str):
    """criterion 2: the top-level nodes of entity_ontology.json and verb_ontology.json sit directly under ALL."""
    conn, _, ontology = _seeded_json()
    assert top_level in {child.name for child in ontology.root.children}  # guard
    assert conn.node(top_level)["parent_id"] == conn.node("ALL")["id"]


def test_c2_each_rows_parent_is_the_row_of_its_json_parent():
    """criterion 2: each row's parent_id points at the row of the node's parent in the JSON tree."""
    conn, _, ontology = _seeded_json()
    for node, parent in _walk(ontology.root):
        row = conn.node(node.name)
        if parent is None:
            assert row["parent_id"] is None
        else:
            assert conn.node_by_id(row["parent_id"])["name"] == parent.name, node.name


def test_c2_norp_children_get_derived_mappings_and_no_blank_mappings():
    """criterion 2: the NORP children whose JSON mappings are [""] get derived entity:<name> rows, never blank ones."""
    conn, _, _ = _seeded_json()
    pairs = conn.mapping_pairs()
    for name in ("Nationality", "Religious_Group", "Political_Group"):
        conn.node(name)  # the node itself is still inserted
        assert [m for n, m in pairs if n == name] == [f"entity:{name.lower()}"], name
    assert [m for n, m in pairs if n == "NORP"] == ["entity:norp"]
    assert all(m.strip() for _, m in pairs), "an empty mapping was inserted"


def test_c2_blank_mappings_on_a_constructed_node_are_skipped():
    """criterion 2: mappings that are empty or only whitespace are never inserted, even when the ontology holds them."""
    tree = Tree()
    tree.add(
        "Blanky",
        mappings=[OntologyMapping(mapping=""), OntologyMapping(mapping="  "), OntologyMapping(mapping="real")],
    )
    ontology = tree.build()
    assert len(ontology["Blanky"].mappings) == 3  # guard: the blank mappings reach the seed
    conn = FakeConnection()
    result = _seed().seed_ontology(conn, ontology)
    assert conn.mapping_pairs() == [("Blanky", "real")]
    assert result.mappings_inserted == 1


def test_c2_small_ontology_inserts_parents_before_children():
    """criterion 2: parents are inserted before their children, so each child's parent_id is a real row id."""
    conn = FakeConnection()
    result = _seed().seed_ontology(conn, _small_ontology())
    order = [r["name"] for r in conn.tables[ONTOLOGY]]
    assert order.index("ALL") < order.index("Entity") < order.index("Person")
    assert order.index("Entity") < order.index("Place")
    assert conn.node_by_id(conn.node("Person")["parent_id"])["name"] == "Entity"
    assert result == _seed().SeedResult(nodes_inserted=5, mappings_inserted=4)


# --------------------------------------------------------------------------------------------------------------------
# Criterion 3: match by name; never update; add missing nodes under existing parents; add missing mappings
# --------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def prepopulated() -> FakeConnection:
    """ALL, Entity (stored under a different path than the JSON one) and an edited Person, with one Person mapping."""
    conn = FakeConnection()
    all_id = conn.add_node("ALL", "ALL", None, description="ALL", color="RED", id=10)
    entity_id = conn.add_node("Entity", "ALL.Things", all_id, description="Entity description", color="BLUE", id=11)
    person_id = conn.add_node(
        "Person",
        "ALL.Things.Person",
        entity_id,
        description="edited through the API",
        color="PINK",
        properties={"custom": {"value": "kept", "dataType": "string"}},
        id=12,
    )
    conn.add_mapping(person_id, "per")
    return conn


def test_c3_existing_rows_are_never_updated(prepopulated: FakeConnection):
    """criterion 3: an edited description, color or properties on an existing row stays as it was."""
    before = {r["name"]: dict(r) for r in prepopulated.tables[ONTOLOGY]}
    _seed().seed_ontology(prepopulated, _small_ontology())
    for name, row in before.items():
        assert prepopulated.node(name) == row, name
    assert "update" not in prepopulated.kinds()
    assert "delete" not in prepopulated.kinds()


def test_c3_missing_node_goes_under_its_parents_existing_row(prepopulated: FakeConnection):
    """criterion 3: a missing node is inserted with the existing parent's id and that row's path plus its name."""
    _seed().seed_ontology(prepopulated, _small_ontology())
    place = prepopulated.node("Place")
    assert place["parent_id"] == 11
    assert str(place["path"]) == "ALL.Things.Place"
    event = prepopulated.node("Event")
    assert event["parent_id"] == 10
    assert str(event["path"]) == "ALL.Event"


def test_c3_missing_mapping_is_added_to_the_existing_node(prepopulated: FakeConnection):
    """criterion 3: a mapping missing from an existing node is added to that node's row; present ones aren't doubled."""
    _seed().seed_ontology(prepopulated, _small_ontology())
    person_mappings = sorted(m["mapping"] for m in prepopulated.tables[MAPPINGS] if m["ontology_id"] == 12)
    assert person_mappings == ["entity:per", "per"]
    assert sorted(m["mapping"] for m in prepopulated.tables[MAPPINGS] if m["ontology_id"] == 11) == ["entity"]


def test_c3_result_counts_only_what_was_missing(prepopulated: FakeConnection):
    """criterion 3: only Place and Event are new nodes; entity, entity:per and entity:loc are the new mappings."""
    result = _seed().seed_ontology(prepopulated, _small_ontology())
    assert result == _seed().SeedResult(nodes_inserted=2, mappings_inserted=3)
    assert len(prepopulated.tables[ONTOLOGY]) == 5
    assert len(prepopulated.tables[MAPPINGS]) == 4


def test_c3_reseeding_the_json_ontology_restores_only_what_was_removed():
    """criterion 3: after an API-style edit plus a removed leaf and mapping, a reseed keeps the edit and restores the
    removed leaf under its parent's row and the removed mapping on its node, without any UPDATE."""
    conn, _, _ = _seeded_json()
    person = conn.node("Person")
    person["description"] = "edited"
    person["color"] = "ORANGE"
    leaf = conn.node("Nationality")
    conn.tables[ONTOLOGY].remove(leaf)
    removed_mapping = next(m for m in conn.tables[MAPPINGS] if m["ontology_id"] == person["id"])
    conn.tables[MAPPINGS].remove(removed_mapping)
    conn.statements.clear()

    result = _seed().seed_ontology(conn, json_ontology_provider())

    assert result == _seed().SeedResult(nodes_inserted=1, mappings_inserted=2)
    assert conn.node("Person")["description"] == "edited"
    assert conn.node("Person")["color"] == "ORANGE"
    restored = conn.node("Nationality")
    assert restored["parent_id"] == conn.node("NORP")["id"]
    assert str(restored["path"]) == f"{conn.node('NORP')['path']}.Nationality"
    assert (person["id"], removed_mapping["mapping"]) in {
        (m["ontology_id"], m["mapping"]) for m in conn.tables[MAPPINGS]
    }
    assert (restored["id"], "entity:nationality") in {
        (m["ontology_id"], m["mapping"]) for m in conn.tables[MAPPINGS]
    }
    assert set(conn.kinds()) <= {"select", "insert"}, conn.statements


# --------------------------------------------------------------------------------------------------------------------
# Criterion 4: a second run inserts nothing
# --------------------------------------------------------------------------------------------------------------------


def test_c4_second_json_seed_inserts_nothing():
    """criterion 4: seeding the JSON ontology twice inserts nothing the second time."""
    conn, _, _ = _seeded_json()
    rows_before = [dict(r) for r in conn.tables[ONTOLOGY]]
    mappings_before = [dict(m) for m in conn.tables[MAPPINGS]]
    conn.statements.clear()
    result = _seed().seed_ontology(conn, json_ontology_provider())
    assert result == _seed().SeedResult(nodes_inserted=0, mappings_inserted=0)
    assert conn.inserts() == [], conn.statements
    assert conn.tables[ONTOLOGY] == rows_before
    assert conn.tables[MAPPINGS] == mappings_before


def test_c4_second_small_seed_inserts_nothing():
    """criterion 4: the same holds for a small ontology seeded twice on one connection."""
    conn = FakeConnection()
    seed = _seed()
    first = seed.seed_ontology(conn, _small_ontology())
    assert first.nodes_inserted == 5
    conn.statements.clear()
    second = seed.seed_ontology(conn, _small_ontology())
    assert second == seed.SeedResult(nodes_inserted=0, mappings_inserted=0)
    assert set(conn.kinds()) <= {"select"}, conn.statements


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5: a duplicate name or an unknown parent fails, naming the node, before any SQL
# --------------------------------------------------------------------------------------------------------------------


def _duplicate_sibling() -> Ontology:
    tree = Tree()
    tree.add("Entity")
    tree.add("Twin", parent="Entity")
    tree.add("Twin", parent="Entity")
    return tree.build()


def _duplicate_across_branches() -> Ontology:
    tree = Tree()
    tree.add("Entity")
    tree.add("Event")
    tree.add("Deep", parent="Entity")
    tree.add("Echo_Node", parent="Deep")
    tree.add("Echo_Node", parent="Event")
    return tree.build()


def _duplicate_of_root() -> Ontology:
    tree = Tree()
    tree.add("Entity")
    tree.add("ALL", parent="Entity")
    return tree.build()


def _orphan() -> Ontology:
    tree = Tree()
    tree.add("Entity")
    tree.add("Lost_Child", parent="Entity", parent_id=999)
    return tree.build()


def _orphan_under_a_new_parent() -> Ontology:
    tree = Tree()
    tree.add("Entity")
    tree.add("Branch", parent="Entity")
    tree.add("Stray_Leaf", parent="Branch", parent_id=-5)
    return tree.build()


def _parent_id_of_another_existing_node() -> Ontology:
    """Person sits under Entity in the tree, but its parent_id is Event's id: a real node, just the wrong one."""
    tree = Tree()
    tree.add("Entity")
    event = tree.add("Event")
    tree.add("Person", parent="Entity", parent_id=event.id)
    return tree.build()


def _parent_id_is_its_own_id() -> Ontology:
    tree = Tree()
    tree.add("Entity")
    tree.add("Narcissus", parent="Entity", parent_id=tree.next_id)  # the id Tree.add is about to give it
    return tree.build()


def _root_with_a_parent_id() -> Ontology:
    tree = Tree()
    entity = tree.add("Entity")
    tree.root.parent_id = entity.id
    return tree.build()


def _named(name: str) -> Callable[[], Ontology]:
    def build() -> Ontology:
        tree = Tree()
        tree.add("Entity")
        tree.add(name, parent="Entity")
        return tree.build()

    return build


BAD_ONTOLOGIES: list[tuple[str, Callable[[], Ontology], str]] = [
    ("duplicate-sibling", _duplicate_sibling, "Twin"),
    ("duplicate-across-branches", _duplicate_across_branches, "Echo_Node"),
    ("duplicate-of-root", _duplicate_of_root, "ALL"),
    ("missing-parent", _orphan, "Lost_Child"),
    ("missing-parent-deeper", _orphan_under_a_new_parent, "Stray_Leaf"),
    ("parent-id-of-another-node", _parent_id_of_another_existing_node, "Person"),
    ("parent-id-is-own-id", _parent_id_is_its_own_id, "Narcissus"),
    ("root-with-parent-id", _root_with_a_parent_id, "ALL"),
    ("name-with-space", _named("Bad Name"), "Bad Name"),
    ("name-with-dot", _named("Foo.Bar"), "Foo.Bar"),
    ("empty-name", _named(""), ""),
    ("non-ascii-name", _named("Café"), "Café"),
    ("name-with-trailing-newline", _named("Trailing_Newline\n"), "Trailing_Newline"),
]


@pytest.mark.parametrize(
    ("build", "node"), [(b, n) for _, b, n in BAD_ONTOLOGIES], ids=[i for i, _, _ in BAD_ONTOLOGIES]
)
def test_c5_bad_ontology_raises_an_error_naming_the_node(build: Callable[[], Ontology], node: str):
    """criterion 5: a duplicate node name or a node whose parent can't be found raises OntologySeedError naming it."""
    seed = _seed()
    with pytest.raises(seed.OntologySeedError) as info:
        seed.seed_ontology(FakeConnection(), build())
    assert node in str(info.value)


@pytest.mark.parametrize(
    ("build", "node"), [(b, n) for _, b, n in BAD_ONTOLOGIES], ids=[i for i, _, _ in BAD_ONTOLOGIES]
)
def test_c5_bad_ontology_runs_no_sql(build: Callable[[], Ontology], node: str):
    """criterion 5: the ontology is validated before any statement runs, so nothing is read or written."""
    seed = _seed()
    conn = FakeConnection()
    with pytest.raises(seed.OntologySeedError):
        seed.seed_ontology(conn, build())
    assert conn.statements == []
    assert conn.tables[ONTOLOGY] == [] and conn.tables[MAPPINGS] == []
    assert conn.transaction_calls == []


def test_c5_bad_default_ontology_raises_before_sql(monkeypatch: pytest.MonkeyPatch):
    """criterion 5: the check also covers the default json_ontology_provider() ontology."""
    seed = _seed()
    monkeypatch.setattr(seed, "json_ontology_provider", _duplicate_sibling)
    conn = FakeConnection()
    with pytest.raises(seed.OntologySeedError, match="Twin"):
        seed.seed_ontology(conn)
    assert conn.statements == []


def test_c5_bad_ontology_leaves_existing_rows_alone(prepopulated: FakeConnection):
    """criterion 5: a failing load on a populated database changes nothing in it."""
    before = ([dict(r) for r in prepopulated.tables[ONTOLOGY]], [dict(m) for m in prepopulated.tables[MAPPINGS]])
    with pytest.raises(_seed().OntologySeedError):
        _seed().seed_ontology(prepopulated, _orphan())
    assert (prepopulated.tables[ONTOLOGY], prepopulated.tables[MAPPINGS]) == before
    assert prepopulated.statements == []


# --------------------------------------------------------------------------------------------------------------------
# Criteria 5 and 6: the `seed-ontology` CLI command
# --------------------------------------------------------------------------------------------------------------------


class FakeTransaction:
    """Stands in for ``engine.begin()``: yields the connection and records commit or rollback on exit."""

    def __init__(self, conn: FakeConnection) -> None:
        self.conn = conn
        self.committed = False
        self.rolled_back = False

    def __enter__(self) -> FakeConnection:
        return self.conn

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        if exc_type is None:
            self.committed = True
        else:
            self.rolled_back = True
        return False


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch):
    """Patch the CLI's engine factory and config; push, create_all and create_hash_partitions are spies."""

    def setup(
        ontology: Callable[[], Ontology] = _small_ontology, real_seed: bool = True, real_push: bool = False
    ) -> SimpleNamespace:
        db = _db()
        seed = _seed()
        conn = FakeConnection()
        transactions: list[FakeTransaction] = []

        def begin() -> FakeTransaction:
            tx = FakeTransaction(conn)
            transactions.append(tx)
            return tx

        engine = MagicMock(name="Engine")
        engine.begin.side_effect = begin
        create_engine = MagicMock(name="create_engine", return_value=engine)
        monkeypatch.setattr(db, "create_engine", create_engine)
        monkeypatch.setattr(db, "config", SimpleNamespace(require_database_url=lambda: FAKE_DB_URL))
        monkeypatch.setattr(seed, "json_ontology_provider", ontology)
        create_all = MagicMock(name="create_all")
        monkeypatch.setattr(Base.metadata, "create_all", create_all)
        # With real_push these spies wrap the real functions, so push really runs its extension and partition SQL on
        # the fake connection and then the real seed; otherwise they are plain stubs.
        partitions = MagicMock(name="create_hash_partitions", wraps=db.create_hash_partitions if real_push else None)
        monkeypatch.setattr(db, "create_hash_partitions", partitions)
        push = MagicMock(name="push", wraps=db.push if real_push else None)
        monkeypatch.setattr(db, "push", push)
        seed_spy = MagicMock(name="seed_ontology", wraps=db.seed_ontology)
        monkeypatch.setattr(db, "seed_ontology", seed_spy)

        def run(argv: list[str]) -> int:
            try:
                code = db.main(argv)
            except SystemExit as exit_:
                code = exit_.code
            return 0 if code is None else code  # pyright: ignore[reportReturnType]

        return SimpleNamespace(
            run=run,
            conn=conn,
            engine=engine,
            create_engine=create_engine,
            transactions=transactions,
            create_all=create_all,
            partitions=partitions,
            push=push,
            seed=seed_spy,
        )

    return setup


def test_c6_cli_seed_ontology_runs_only_the_seed_in_one_transaction(cli: Any):
    """criterion 6: `seed-ontology` runs seed_ontology(conn) alone inside one committed begin() and exits 0."""
    env = cli()
    assert env.run(["seed-ontology"]) == 0
    env.create_engine.assert_called_once()
    assert env.engine.begin.call_count == 1
    assert len(env.transactions) == 1 and env.transactions[0].committed
    env.seed.assert_called_once()
    assert env.seed.call_args.args[0] is env.conn
    env.push.assert_not_called()
    env.create_all.assert_not_called()
    env.partitions.assert_not_called()
    assert not [s for k, s in env.conn.statements if k == "text"], env.conn.statements  # no CREATE EXTENSION
    assert sorted(r["name"] for r in env.conn.tables[ONTOLOGY]) == ["ALL", "Entity", "Event", "Person", "Place"]


def test_c6_cli_seed_ontology_uses_a_sync_psycopg_engine(cli: Any):
    """criterion 6: like push, seed-ontology builds a sync psycopg engine from the configured URL."""
    env = cli()
    assert env.run(["seed-ontology"]) == 0
    call = env.create_engine.call_args
    url = call.args[0] if call.args else call.kwargs["url"]
    assert str(url).startswith("postgresql+psycopg://")


def test_c6_cli_seed_ontology_disposes_the_engine_once(cli: Any):
    """criterion 6: the engine is disposed of exactly once after a successful seed."""
    env = cli()
    assert env.run(["seed-ontology"]) == 0
    assert env.engine.dispose.call_count == 1


def test_c6_cli_seed_ontology_logs_success(cli: Any, caplog: pytest.LogCaptureFixture):
    """criterion 6: a successful seed logs no errors."""
    env = cli()
    with caplog.at_level(logging.DEBUG):
        assert env.run(["seed-ontology"]) == 0
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


@pytest.mark.parametrize(("build", "node"), [(_duplicate_sibling, "Twin"), (_orphan, "Lost_Child")])
def test_c5_cli_seed_failure_exits_non_zero_without_committing(cli: Any, build: Callable[[], Ontology], node: str):
    """criterion 5: a bad ontology exits non-zero; the error leaves begin() so the transaction is rolled back."""
    env = cli(ontology=build)
    assert env.run(["seed-ontology"]) != 0
    assert env.engine.begin.call_count == 1
    tx = env.transactions[0]
    assert tx.rolled_back and not tx.committed, "the failed seed was committed"
    assert env.conn.statements == []
    assert env.conn.tables[ONTOLOGY] == []


@pytest.mark.parametrize(("build", "node"), [(_duplicate_sibling, "Twin"), (_orphan, "Lost_Child")])
def test_c5_cli_seed_failure_logs_an_error_naming_the_node(
    cli: Any, caplog: pytest.LogCaptureFixture, build: Callable[[], Ontology], node: str
):
    """criterion 5: the failure is logged at ERROR level and names the offending node."""
    env = cli(ontology=build)
    with caplog.at_level(logging.DEBUG):
        env.run(["seed-ontology"])
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors, "no error was logged"
    assert any(node in r.getMessage() for r in errors), [r.getMessage() for r in errors]


def test_c5_cli_seed_failure_disposes_the_engine_once(cli: Any):
    """criterion 5: the engine is disposed of exactly once when the seed fails."""
    env = cli(ontology=_duplicate_sibling)
    assert env.run(["seed-ontology"]) != 0
    assert env.engine.dispose.call_count == 1


def test_c5_cli_seed_failure_never_reveals_the_database_url(
    cli: Any, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
):
    """criterion 5: neither the log (messages and tracebacks) nor stdout/stderr include the database URL."""
    env = cli(ontology=_orphan)
    with caplog.at_level(logging.DEBUG):
        code = env.run(["seed-ontology"])
    assert code != 0
    out = capsys.readouterr()
    handler_text = "\n".join(logging.Formatter("%(message)s").format(r) for r in caplog.records)
    for channel, text in {"log": caplog.text + handler_text, "stdout": out.out, "stderr": out.err}.items():
        leaked = [fragment for fragment in URL_FRAGMENTS if fragment in text]
        assert not leaked, f"{channel} leaks database URL parts {leaked}"


def test_c6_python_dash_m_knows_the_seed_ontology_command(tmp_path: Path):
    """criterion 6: `python -m lang3s.services.db seed-ontology --help` is a recognised command (exit 0)."""
    env = {**os.environ, "DATABASE_URL": "postgresql://nobody:nothing@127.0.0.1:1/none"}
    # A relative LANG3S_ENV_FILE (e.g. `../.env` from `pnpm uv`) does not resolve from the temp cwd below.
    env.pop("LANG3S_ENV_FILE", None)
    result = subprocess.run(
        [sys.executable, "-m", "lang3s.services.db", "seed-ontology", "--help"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=env,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stdout + result.stderr


# --------------------------------------------------------------------------------------------------------------------
# Review follow-ups
# --------------------------------------------------------------------------------------------------------------------


def test_c5_parent_mismatch_error_names_the_node_and_its_tree_parent_is_not_used():
    """criterion 5: a parent_id that points at an existing node other than the tree parent is rejected before SQL."""
    seed = _seed()
    conn = FakeConnection()
    with pytest.raises(seed.OntologySeedError, match="Person"):
        seed.seed_ontology(conn, _parent_id_of_another_existing_node())
    assert conn.statements == []


@pytest.mark.parametrize("name", ["Well-Known_Name2", "lower_case", "X", "123"])
def test_c1_ltree_label_names_are_accepted(name: str):
    """criterion 1: names made only of letters, digits, '_' and '-' are valid ltree labels and are loaded."""
    conn = FakeConnection()
    result = _seed().seed_ontology(conn, _named(name)())
    assert result.nodes_inserted == 3
    assert str(conn.node(name)["path"]) == f"ALL.Entity.{name}"


def test_c1_own_inheritable_property_is_stored_without_defined_by():
    """criterion 1: Ontology sets definedBy to the node's own path for its inheritable properties; the stored dict
    is the property's JSON dump without definedBy (it is derived from the tree when the ontology is rebuilt)."""
    tree = Tree()
    tree.add(
        "Holder", properties={"flag": OntologyProperty(value=True, dataType="boolean", inherit=True, display=True)}
    )
    tree.add("Heir", parent="Holder")
    ontology = tree.build()
    assert ontology["Holder"].properties["flag"].definedBy == ontology["Holder"].path  # guard
    conn = FakeConnection()
    _seed().seed_ontology(conn, ontology)
    stored = conn.node("Holder")["properties"]
    assert stored == {
        "flag": ontology["Holder"].properties["flag"].model_dump(mode="json", exclude_none=True, exclude={"definedBy"})
    }
    assert "definedBy" not in stored["flag"]
    assert conn.node("Heir")["properties"] == {}


def test_c1_json_properties_are_stored_without_defined_by():
    """criterion 1: no stored property of any JSON node carries a definedBy key."""
    conn, _, _ = _seeded_json()
    offenders = [
        (row["name"], key)
        for row in conn.tables[ONTOLOGY]
        for key, value in row["properties"].items()
        if "definedBy" in value
    ]
    assert offenders == []


def test_c1_mapping_is_stored_stripped():
    """criterion 1: a mapping with surrounding whitespace is stored stripped (OntologyMapping already lowercases)."""
    tree = Tree()
    node = tree.add("Agent", mappings=[OntologyMapping(mapping=" PER ")])
    assert [m.mapping for m in node.mappings] == [" per "]  # guard: the padded value reaches the seed
    conn = FakeConnection()
    result = _seed().seed_ontology(conn, tree.build())
    assert conn.mapping_pairs() == [("Agent", "per")]
    assert result.mappings_inserted == 1


def test_c3_stripped_mapping_already_in_the_database_is_not_inserted():
    """criterion 3: the existing-mapping lookup uses the stripped value, so " per " matches a stored "per"."""
    conn = FakeConnection()
    all_id = conn.add_node("ALL", "ALL", None, id=10)
    agent_id = conn.add_node("Agent", "ALL.Agent", all_id, id=11)
    conn.add_mapping(agent_id, "per")
    tree = Tree()
    tree.add("Agent", mappings=[OntologyMapping(mapping=" per ")])
    result = _seed().seed_ontology(conn, tree.build())
    assert result == _seed().SeedResult(nodes_inserted=0, mappings_inserted=0)
    assert conn.inserts() == [], conn.statements
    assert conn.mapping_pairs() == [("Agent", "per")]


def test_c1_duplicate_mappings_within_one_node_become_one_row():
    """criterion 1: "per", "PER" and " per " on one node are the same mapping and become one row."""
    tree = Tree()
    node = tree.add("Agent")
    node.mappings = [OntologyMapping(mapping="per"), OntologyMapping(mapping="PER"), OntologyMapping(mapping=" per ")]
    ontology = tree.build()
    assert len(ontology["Agent"].mappings) == 3  # guard: all three reach the seed
    conn = FakeConnection()
    result = _seed().seed_ontology(conn, ontology)
    assert conn.mapping_pairs() == [("Agent", "per")]
    assert result.mappings_inserted == 1


def test_c3_missing_intermediate_node_is_inserted_without_moving_its_existing_child():
    """criterion 3: with ALL and Person in the database and ALL->Entity->Person->Politician in the JSON, Entity goes
    under ALL, the Person row is left exactly as it was, and Politician goes under Person's existing row."""
    conn = FakeConnection()
    all_id = conn.add_node("ALL", "ALL", None, id=10)
    person_id = conn.add_node("Person", "ALL.Person", all_id, id=12)
    person_before = dict(conn.node("Person"))
    tree = Tree()
    tree.add("Entity")
    tree.add("Person", parent="Entity")
    tree.add("Politician", parent="Person")

    result = _seed().seed_ontology(conn, tree.build())

    assert result.nodes_inserted == 2
    entity = conn.node("Entity")
    assert entity["parent_id"] == all_id
    assert str(entity["path"]) == "ALL.Entity"
    assert conn.node("Person") == person_before
    politician = conn.node("Politician")
    assert politician["parent_id"] == person_id
    assert str(politician["path"]) == "ALL.Person.Politician"


# -- the fake itself ---------------------------------------------------------------------------------------------------


def test_fake_connection_rejects_a_plain_str_path():
    """The fake runs LtreeType's bind processor, so a str path fails as it would with SQLAlchemy and Postgres."""
    conn = FakeConnection()
    with pytest.raises(AttributeError):
        conn.execute(insert(OntologyModel).values(name="X", color="RED", path="ALL.X"))
    assert conn.tables[ONTOLOGY] == []


def test_fake_connection_rejects_null_properties_and_defaults_absent_ones():
    """properties=None is a NOT NULL violation; leaving properties out gets the {} server default."""
    conn = FakeConnection()
    with pytest.raises(IntegrityError):
        conn.execute(insert(OntologyModel).values(name="X", color="RED", path=Ltree("X"), properties=None))
    assert conn.tables[ONTOLOGY] == []
    conn.execute(insert(OntologyModel).values(name="Y", color="RED", path=Ltree("Y")))
    assert conn.node("Y")["properties"] == {}
    assert str(conn.node("Y")["path"]) == "Y"


# -- push CLI with a bad ontology --------------------------------------------------------------------------------------


PUSH_BAD: list[tuple[str, Callable[[], Ontology], str]] = [
    ("duplicate-sibling", _duplicate_sibling, "Twin"),
    ("missing-parent", _orphan, "Lost_Child"),
    ("parent-id-of-another-node", _parent_id_of_another_existing_node, "Person"),
    ("name-with-space", _named("Bad Name"), "Bad Name"),
]


@pytest.mark.parametrize(("build", "node"), [(b, n) for _, b, n in PUSH_BAD], ids=[i for i, _, _ in PUSH_BAD])
def test_c5_cli_push_with_a_bad_ontology_fails_without_committing(
    cli: Any,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    build: Callable[[], Ontology],
    node: str,
):
    """criterion 5: `push` with a bad default ontology runs the schema steps and then the real seed; the seed error
    leaves begin() (nothing committed), is logged at ERROR naming the node, the engine is disposed once, and the
    database URL appears nowhere."""
    env = cli(ontology=build, real_push=True)
    with caplog.at_level(logging.DEBUG):
        code = env.run(["push"])
    assert code != 0
    env.push.assert_called_once()
    env.create_all.assert_called_once()
    env.seed.assert_called_once()
    assert any("CREATE EXTENSION" in sql.upper() for kind, sql in env.conn.statements if kind == "text")
    assert any("PARTITION OF" in sql.upper() for kind, sql in env.conn.statements if kind == "text")
    assert env.engine.begin.call_count == 1
    tx = env.transactions[0]
    assert tx.rolled_back and not tx.committed, "the failed push was committed"
    assert [k for k, _ in env.conn.statements if k in ("select", "insert")] == []
    assert env.conn.tables[ONTOLOGY] == [] and env.conn.tables[MAPPINGS] == []
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert any(node in r.getMessage() for r in errors), [r.getMessage() for r in errors]
    assert env.engine.dispose.call_count == 1
    out = capsys.readouterr()
    handler_text = "\n".join(logging.Formatter("%(message)s").format(r) for r in caplog.records)
    for channel, text in {"log": caplog.text + handler_text, "stdout": out.out, "stderr": out.err}.items():
        leaked = [fragment for fragment in URL_FRAGMENTS if fragment in text]
        assert not leaked, f"{channel} leaks database URL parts {leaked}"


# -- round trip through the repository's tree builder ------------------------------------------------------------------


def _models_from(conn: FakeConnection) -> list[OntologyModel]:
    """Transient ORM rows (no session), as the repository would load them from the fake's tables."""
    models: list[OntologyModel] = []
    for row in conn.tables[ONTOLOGY]:
        model = OntologyModel(
            id=row["id"],
            name=row["name"],
            parent_id=row["parent_id"],
            description=row["description"],
            color=row["color"],
            path=Ltree(str(row["path"])),
            properties=row["properties"],
        )
        model.mappings = [
            AnnotationOntologyMappingModel(id=m["id"], mapping=m["mapping"], ontology_id=m["ontology_id"])
            for m in conn.tables[MAPPINGS]
            if m["ontology_id"] == row["id"]
        ]
        models.append(model)
    return models


def _properties(node: OntologyEntry) -> dict[str, Any]:
    return {key: prop.model_dump(mode="json") for key, prop in node.properties.items()}


def test_c1_seeded_rows_rebuild_the_json_ontology():
    """criterion 1: the rows the seed writes, read back through the repository's _build_schema, give the same
    ontology as json_ontology_provider(): paths, names, descriptions, colors, parents, mappings and properties."""
    conn, _, ontology = _seeded_json()
    rebuilt = _build_schema(_models_from(conn))

    expected = {node.path: node for node, _ in _walk(ontology.root)}
    actual = {node.path: node for node, _ in _walk(rebuilt.root)}
    assert set(actual) == set(expected)
    for path, want in expected.items():
        got = actual[path]
        assert got.name == want.name, path
        assert got.description == want.description, path
        assert got.color == want.color, path
        want_parent = want.parent_node.name if want.parent_node is not None else None
        got_parent = got.parent_node.name if got.parent_node is not None else None
        assert got_parent == want_parent, path
        assert {m.mapping for m in got.mappings} == set(_non_empty_mappings(want)), path
        assert _properties(got) == _properties(want), path
