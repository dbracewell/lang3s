"""Story 028-ontology-add-delete-concept: creating and deleting an ontology concept is saved.

Acceptance criteria covered here (backend half):
  criterion 1: create and delete routes with camelCase operation ids, each checking ``Permissions.ontology.edit``
               and returning 403 without it.
  criterion 2: creating under an unknown parent returns 404, creating a duplicate name returns 409, and neither
               writes anything.
  criterion 3: deleting a concept with children returns 409 and deletes nothing; deleting an unknown concept
               returns 404.
  criterion 7: services tests cover every route outcome above.

The database session is an ``AsyncMock``. Lookups by primary key (the parent on create, the concept on delete) are
expected to go through ``session.get``; the global name-uniqueness check and the "has children" check are expected
to go through ``session.scalar`` (as ``OntologyRepository.name_exists`` already does).
"""

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy_utils import Ltree

from lang3s.nlp.ontology.core import IsolatedOntologyEntry
from lang3s.services.apps.main import global_coded_exception_handler
from lang3s.services.common.exceptions import CodedException, ConflictException, NotFoundException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.ontology.models import OntologyModel
from lang3s.services.domain.ontology.repository import OntologyRepository
from lang3s.services.domain.ontology.router import get_ontology_repository, ontology_router

EDITOR = AuthedUser(user_id="editor-1", role="modeller", permissions={"ontology": ["edit"]})
NO_PERMS = AuthedUser(user_id="viewer-1", role="user", permissions={})
OTHER_PERMS = AuthedUser(
    user_id="loader-1",
    role="dataLoader",
    permissions={"metadata": ["edit"], "job": ["list", "get", "create", "delete"]},
)


def _create_schema() -> Any:
    """Import the new request schema lazily so each test fails on its own while it is missing."""
    from lang3s.services.domain.ontology.schemas import OntologyConceptCreate

    return OntologyConceptCreate


def _parent_model() -> OntologyModel:
    return OntologyModel(
        id=1,
        name="Entity",
        parent_id=0,
        description="Things",
        color="dodger-blue",
        path=Ltree("ALL.Entity"),
        properties={},
    )


def _concept_model(*, concept_id: int = 7, parent_id: int | None = 1, children: list[OntologyModel] | None = None):
    model = OntologyModel(
        id=concept_id,
        name="Person",
        parent_id=parent_id,
        description="A person",
        color="dodger-blue",
        path=Ltree("ALL.Entity.Person") if parent_id is not None else Ltree("ALL"),
        properties={},
    )
    model.children = children or []
    return model


def _entry(**overrides: Any) -> IsolatedOntologyEntry:
    data: dict[str, Any] = {
        "id": 42,
        "name": "NewThing",
        "path": "ALL.Entity.NewThing",
        "description": "A new thing",
        "color": "dodger-blue",
        "parent_id": 1,
    }
    data.update(overrides)
    return IsolatedOntologyEntry(**data)


# --------------------------------------------------------------------------------------------------------------------
# OntologyConceptCreate schema
# --------------------------------------------------------------------------------------------------------------------


def test_criterion_2_create_schema_accepts_valid_input_and_defaults_description():
    schema = _create_schema()
    item = schema(parent_id=1, name="New_Thing-2")
    assert item.parent_id == 1
    assert item.name == "New_Thing-2"
    assert item.description == ""

    assert schema(parent_id=1, name="a" * 64, description="d" * 2000).name == "a" * 64


@pytest.mark.parametrize(
    "name",
    ["", "bad name!", "a.b", "has space", "semi;colon", "a" * 65],
)
def test_criterion_2_create_schema_rejects_invalid_names(name: str):
    schema = _create_schema()
    with pytest.raises(ValidationError):
        schema(parent_id=1, name=name)


def test_criterion_2_create_schema_rejects_long_description_and_missing_parent():
    schema = _create_schema()
    with pytest.raises(ValidationError):
        schema(parent_id=1, name="Ok", description="d" * 2001)
    with pytest.raises(ValidationError):
        schema(name="Ok")


# --------------------------------------------------------------------------------------------------------------------
# OntologyRepository.create_concept
# --------------------------------------------------------------------------------------------------------------------


def _session() -> AsyncMock:
    session = AsyncMock()
    session.add = MagicMock()
    return session


@pytest.mark.anyio
async def test_criterion_2_create_concept_adds_child_with_parent_path_and_color_then_commits():
    schema = _create_schema()
    session = _session()
    session.get.return_value = _parent_model()
    session.scalar.return_value = None  # name is not taken

    order: list[str] = []

    def fake_add(model: OntologyModel) -> None:
        order.append("add")
        model.id = 42

    session.add.side_effect = fake_add
    session.commit.side_effect = lambda *_a, **_kw: order.append("commit")
    session.refresh.side_effect = lambda *_a, **_kw: order.append("refresh")

    repo = OntologyRepository(session)
    result = await repo.create_concept(schema(parent_id=1, name="NewThing", description="A new thing"))

    session.add.assert_called_once()
    added = session.add.call_args.args[0]
    assert isinstance(added, OntologyModel)
    assert added.parent_id == 1
    assert added.name == "NewThing"
    assert added.description == "A new thing"
    assert added.color == "dodger-blue"
    assert added.properties == {}
    assert str(added.path) == "ALL.Entity.NewThing"

    assert order == ["add", "commit", "refresh"]
    session.rollback.assert_not_awaited()

    assert isinstance(result, IsolatedOntologyEntry)
    assert result.id == 42
    assert result.name == "NewThing"
    assert result.path == "ALL.Entity.NewThing"
    assert result.parent_id == 1
    assert result.color == "dodger-blue"
    assert result.description == "A new thing"
    assert result.properties == {}


@pytest.mark.anyio
async def test_criterion_2_create_concept_unknown_parent_raises_not_found_and_writes_nothing():
    schema = _create_schema()
    session = _session()
    session.get.return_value = None
    session.scalar.return_value = None

    repo = OntologyRepository(session)
    with pytest.raises(NotFoundException):
        await repo.create_concept(schema(parent_id=999, name="Orphan"))

    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.anyio
async def test_criterion_2_create_concept_duplicate_name_raises_conflict_and_writes_nothing():
    schema = _create_schema()
    session = _session()
    session.get.return_value = _parent_model()
    session.scalar.return_value = "Person"  # a concept with this name already exists somewhere

    repo = OntologyRepository(session)
    with pytest.raises(ConflictException):
        await repo.create_concept(schema(parent_id=1, name="Person"))

    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.anyio
async def test_criterion_2_create_concept_integrity_error_on_commit_rolls_back_and_raises_conflict():
    schema = _create_schema()
    session = _session()
    session.get.return_value = _parent_model()
    session.scalar.return_value = None
    session.commit.side_effect = IntegrityError("stmt", {}, Exception("duplicate key value violates unique"))

    repo = OntologyRepository(session)
    with pytest.raises(ConflictException):
        await repo.create_concept(schema(parent_id=1, name="Racer"))

    session.rollback.assert_awaited_once()
    session.refresh.assert_not_awaited()


# --------------------------------------------------------------------------------------------------------------------
# OntologyRepository.delete_concept
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_criterion_3_delete_concept_deletes_leaf_and_commits():
    session = _session()
    leaf = _concept_model(concept_id=7, parent_id=1)
    session.get.return_value = leaf
    session.scalar.return_value = None  # no child rows

    repo = OntologyRepository(session)
    result = await repo.delete_concept(7)

    assert result is None
    session.delete.assert_awaited_once_with(leaf)
    session.commit.assert_awaited_once()


@pytest.mark.anyio
async def test_criterion_3_delete_unknown_concept_raises_not_found_and_deletes_nothing():
    session = _session()
    session.get.return_value = None
    session.scalar.return_value = None

    repo = OntologyRepository(session)
    with pytest.raises(NotFoundException):
        await repo.delete_concept(404)

    session.delete.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.anyio
async def test_criterion_3_delete_concept_with_children_raises_conflict_and_deletes_nothing():
    session = _session()
    child = _concept_model(concept_id=8, parent_id=7)
    parent = _concept_model(concept_id=7, parent_id=1, children=[child])
    session.get.return_value = parent
    session.scalar.return_value = 1  # a child row exists (count or child id)

    repo = OntologyRepository(session)
    with pytest.raises(ConflictException):
        await repo.delete_concept(7)

    session.delete.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.anyio
async def test_criterion_3_delete_root_concept_raises_conflict_and_deletes_nothing():
    session = _session()
    root = _concept_model(concept_id=1, parent_id=None)
    session.get.return_value = root
    session.scalar.return_value = None

    repo = OntologyRepository(session)
    with pytest.raises(ConflictException):
        await repo.delete_concept(1)

    session.delete.assert_not_awaited()
    session.commit.assert_not_awaited()


# --------------------------------------------------------------------------------------------------------------------
# Review fixes: row locking and query arguments (criteria 2, 3)
#
# Without a row lock, a child can be created under a concept between ``delete_concept``'s has-children check and its
# commit; ``ON DELETE CASCADE`` would then silently delete that new child. Both the parent on create and the target on
# delete must be loaded ``FOR UPDATE``. The captured statements are compiled with literal binds so the tests check
# which column is filtered, not just that a query ran.
# --------------------------------------------------------------------------------------------------------------------


def _compiled_sql(stmt: Any) -> str:
    from sqlalchemy.dialects import postgresql

    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


@pytest.mark.anyio
async def test_criterion_2_create_concept_locks_the_parent_row_for_update():
    schema = _create_schema()
    session = _session()
    session.get.return_value = _parent_model()
    session.scalar.return_value = None

    def fake_add(model: OntologyModel) -> None:
        model.id = 42

    session.add.side_effect = fake_add

    repo = OntologyRepository(session)
    await repo.create_concept(schema(parent_id=1, name="NewThing", description="A new thing"))

    session.get.assert_awaited_once_with(OntologyModel, 1, with_for_update=True)


@pytest.mark.anyio
async def test_criterion_3_delete_concept_locks_the_target_row_for_update():
    session = _session()
    session.get.return_value = _concept_model(concept_id=7, parent_id=1)
    session.scalar.return_value = None

    repo = OntologyRepository(session)
    await repo.delete_concept(7)

    session.get.assert_awaited_once_with(OntologyModel, 7, with_for_update=True)


@pytest.mark.anyio
async def test_criterion_3_delete_concept_has_children_query_filters_on_parent_id():
    session = _session()
    session.get.return_value = _concept_model(concept_id=7, parent_id=1)
    session.scalar.return_value = None

    repo = OntologyRepository(session)
    await repo.delete_concept(7)

    session.scalar.assert_awaited_once()
    assert session.scalar.await_args is not None
    sql = _compiled_sql(session.scalar.await_args.args[0])
    where = sql.split("WHERE", 1)[1] if "WHERE" in sql else ""
    assert "ontology.parent_id = 7" in where
    assert "ontology.id = 7" not in where


@pytest.mark.anyio
async def test_criterion_2_create_concept_name_query_filters_on_the_submitted_name():
    schema = _create_schema()
    session = _session()
    session.get.return_value = _parent_model()
    session.scalar.return_value = None

    def fake_add(model: OntologyModel) -> None:
        model.id = 42

    session.add.side_effect = fake_add

    repo = OntologyRepository(session)
    await repo.create_concept(schema(parent_id=1, name="NewThing", description="A new thing"))

    session.scalar.assert_awaited_once()
    assert session.scalar.await_args is not None
    sql = _compiled_sql(session.scalar.await_args.args[0])
    where = sql.split("WHERE", 1)[1] if "WHERE" in sql else ""
    assert "ontology.name = 'NewThing'" in where


# --------------------------------------------------------------------------------------------------------------------
# ontology_router (FastAPI TestClient)
# --------------------------------------------------------------------------------------------------------------------


def _build_app(user: AuthedUser, repo: AsyncMock) -> FastAPI:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def coded_handler(request: Any, exc: CodedException) -> Any:
        return await global_coded_exception_handler(request, exc)

    app.include_router(ontology_router)
    app.dependency_overrides[require_auth] = lambda: user
    app.dependency_overrides[get_ontology_repository] = lambda: repo
    return app


def _client(user: AuthedUser, repo: AsyncMock) -> TestClient:
    return TestClient(_build_app(user, repo))


_VALID_BODY = {"parent_id": 1, "name": "NewThing", "description": "A new thing"}


@pytest.mark.parametrize("user", [NO_PERMS, OTHER_PERMS], ids=["no-permissions", "other-permissions"])
def test_criterion_1_routes_return_403_without_ontology_edit_and_never_touch_repository(user: AuthedUser):
    repo = AsyncMock()
    client = _client(user, repo)

    create = client.post("/ontology/concepts", json=_VALID_BODY)
    assert create.status_code == 403
    assert create.json()["code"] == 403

    delete = client.delete("/ontology/concepts/7")
    assert delete.status_code == 403
    assert delete.json()["code"] == 403

    repo.create_concept.assert_not_awaited()
    repo.delete_concept.assert_not_awaited()


def test_criterion_1_create_route_returns_201_with_the_created_entry():
    schema = _create_schema()
    repo = AsyncMock()
    repo.create_concept.return_value = _entry()
    response = _client(EDITOR, repo).post("/ontology/concepts", json=_VALID_BODY)

    assert response.status_code == 201
    body = response.json()
    assert body["id"] == 42
    assert body["name"] == "NewThing"
    assert body["path"] == "ALL.Entity.NewThing"
    assert body["parent_id"] == 1
    assert body["color"] == "dodger-blue"

    repo.create_concept.assert_awaited_once()
    sent = repo.create_concept.call_args.args[0]
    assert isinstance(sent, schema)
    assert (sent.parent_id, sent.name, sent.description) == (1, "NewThing", "A new thing")


def test_criterion_2_create_route_maps_unknown_parent_to_404_error_detail():
    repo = AsyncMock()
    repo.create_concept.side_effect = NotFoundException("Parent concept not found")
    response = _client(EDITOR, repo).post("/ontology/concepts", json={**_VALID_BODY, "parent_id": 999})

    assert response.status_code == 404
    body = response.json()
    assert body["code"] == 404
    assert isinstance(body["detail"], str)


def test_criterion_2_create_route_maps_duplicate_name_to_409_error_detail():
    repo = AsyncMock()
    repo.create_concept.side_effect = ConflictException("Concept name already exists")
    response = _client(EDITOR, repo).post("/ontology/concepts", json=_VALID_BODY)

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == 409
    assert isinstance(body["detail"], str)


@pytest.mark.parametrize(
    "body",
    [
        {"parent_id": 1, "name": "bad name!"},
        {"parent_id": 1, "name": ""},
        {"parent_id": 1, "name": "a" * 65},
        {"parent_id": 1, "name": "Ok", "description": "d" * 2001},
        {"name": "NoParent"},
    ],
    ids=["bad-chars", "empty", "too-long", "long-description", "missing-parent"],
)
def test_criterion_2_create_route_rejects_invalid_body_with_422_and_writes_nothing(body: dict[str, Any]):
    repo = AsyncMock()
    response = _client(EDITOR, repo).post("/ontology/concepts", json=body)

    assert response.status_code == 422
    repo.create_concept.assert_not_awaited()


def test_criterion_3_delete_route_returns_204_with_empty_body():
    repo = AsyncMock()
    repo.delete_concept.return_value = None
    response = _client(EDITOR, repo).delete("/ontology/concepts/7")

    assert response.status_code == 204
    assert response.content == b""
    repo.delete_concept.assert_awaited_once_with(7)


def test_criterion_3_delete_route_maps_unknown_concept_to_404_error_detail():
    repo = AsyncMock()
    repo.delete_concept.side_effect = NotFoundException("Concept not found")
    response = _client(EDITOR, repo).delete("/ontology/concepts/999")

    assert response.status_code == 404
    assert response.json()["code"] == 404


def test_criterion_3_delete_route_maps_concept_with_children_to_409_error_detail():
    repo = AsyncMock()
    repo.delete_concept.side_effect = ConflictException("Concept has child concepts")
    response = _client(EDITOR, repo).delete("/ontology/concepts/7")

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == 409
    assert isinstance(body["detail"], str)


def test_criterion_3_delete_route_rejects_non_integer_id_with_422():
    repo = AsyncMock()
    response = _client(EDITOR, repo).delete("/ontology/concepts/not-a-number")

    assert response.status_code == 422
    repo.delete_concept.assert_not_awaited()


def test_criterion_1_openapi_documents_operation_ids_status_codes_and_409():
    spec = _build_app(EDITOR, AsyncMock()).openapi()
    paths = spec["paths"]

    create = paths["/ontology/concepts"]["post"]
    assert create["operationId"] == "ontologyCreateConcept"
    assert "201" in create["responses"]
    assert "409" in create["responses"]
    assert "404" in create["responses"]
    assert "403" in create["responses"]

    delete = paths["/ontology/concepts/{concept_id}"]["delete"]
    assert delete["operationId"] == "ontologyDeleteConcept"
    assert "204" in delete["responses"]
    assert "409" in delete["responses"]
    assert "404" in delete["responses"]
    assert "403" in delete["responses"]
