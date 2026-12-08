"""Tests for ``OntologyRepository.nodes_with_mappings`` with optional ontology path filtering."""

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy_utils import Ltree

from lang3s.services.domain.ontology.repository import OntologyRepository
from lang3s.services.domain.ontology.schemas import OntologyNodeMapping


def _session_with_rows(rows: list[tuple[int, Ltree, str, str | None]]) -> AsyncMock:
    result = MagicMock()
    result.all.return_value = rows
    session = AsyncMock()
    session.execute.return_value = result
    return session


def _compiled(stmt: Any) -> tuple[str, dict[str, Any]]:
    compiled = stmt.compile(dialect=postgresql.dialect())
    return str(compiled), dict(compiled.params)


@pytest.mark.anyio
@pytest.mark.parametrize("paths", [None, []], ids=["none", "empty-list"])
async def test_nodes_with_mappings_without_paths_queries_all_nodes_and_lowercases_mappings(paths: list[str] | None):
    rows = [
        (1, Ltree("ALL"), "ALL", None),
        (2, Ltree("ALL.Entity.Person"), "Person", "Entity:Person"),
    ]
    session = _session_with_rows(rows)
    repo = OntologyRepository(session)

    result = await repo.nodes_with_mappings(paths)

    assert result == [
        OntologyNodeMapping(1, "ALL", "ALL", None),
        OntologyNodeMapping(2, "ALL.Entity.Person", "Person", "entity:person"),
    ]
    session.execute.assert_awaited_once()
    assert session.execute.await_args is not None
    sql, params = _compiled(session.execute.await_args.args[0])
    assert "WHERE" not in sql
    assert params == {}


@pytest.mark.anyio
async def test_nodes_with_mappings_single_path_filters_by_ltree_descendant():
    rows = [(2, Ltree("ALL.Entity.Person"), "Person", "ENTITY:PERSON")]
    session = _session_with_rows(rows)
    repo = OntologyRepository(session)

    result = await repo.nodes_with_mappings(["ALL.Entity"])

    assert result == [OntologyNodeMapping(2, "ALL.Entity.Person", "Person", "entity:person")]
    assert session.execute.await_args is not None
    sql, params = _compiled(session.execute.await_args.args[0])
    assert "WHERE ontology.path <@" in sql
    assert list(params.values()) == [Ltree("ALL.Entity")]


@pytest.mark.anyio
async def test_nodes_with_mappings_multiple_paths_combines_descendant_predicates_with_or():
    rows = [
        (2, Ltree("ALL.Entity.Person"), "Person", "entity:person"),
        (3, Ltree("ALL.State.Active"), "Active", "state:active"),
    ]
    session = _session_with_rows(rows)
    repo = OntologyRepository(session)

    result = await repo.nodes_with_mappings(["ALL.Entity", "ALL.State"])

    assert len(result) == 2
    assert session.execute.await_args is not None
    sql, params = _compiled(session.execute.await_args.args[0])
    assert "WHERE (ontology.path <@" in sql
    assert ") OR (ontology.path <@" in sql
    assert list(params.values()) == [Ltree("ALL.Entity"), Ltree("ALL.State")]
