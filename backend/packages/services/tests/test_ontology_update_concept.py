"""Story 029-ontology-update-concept: editing a concept's color, properties and mappings is saved.

Acceptance criteria covered here (backend half):
  criterion 1: a PATCH route updates a concept's ``color``, ``properties`` and ``mapping``, with the camelCase
               operation id ``ontologyUpdateConcept``, checks ``Permissions.ontology.edit`` and returns 403 without it.
  criterion 2: fields left out of the request are unchanged; an unknown concept returns 404; an invalid color or
               property definition returns 422 and changes nothing. A mapping owned by another concept returns 409
               and changes nothing.
  criterion 6: services tests cover each route outcome above.

The database session is an ``AsyncMock``. The concept is loaded with ``session.get(..., with_for_update=True)``;
the "mapping owned by another concept" check goes through ``session.scalar`` with a ``select`` on
``AnnotationOntologyMappingModel``.
"""

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy_utils import Ltree

from lang3s.core.constants import COLOR_NAMES
from lang3s.nlp.ontology.core import IsolatedOntologyEntry
from lang3s.services.apps.main import global_coded_exception_handler
from lang3s.services.common.exceptions import CodedException, ConflictException, NotFoundException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.ontology.models import AnnotationOntologyMappingModel, OntologyModel
from lang3s.services.domain.ontology.repository import OntologyRepository
from lang3s.services.domain.ontology.router import get_ontology_repository, ontology_router

EDITOR = AuthedUser(user_id="editor-1", role="modeller", permissions={"ontology": ["edit"]})
NO_PERMS = AuthedUser(user_id="viewer-1", role="user", permissions={})
OTHER_PERMS = AuthedUser(
    user_id="loader-1",
    role="dataLoader",
    permissions={"metadata": ["edit"], "job": ["list", "get", "create", "delete"]},
)

CONCEPT_ID = 7
CONCEPT_PATH = "ALL.Entity.Person"
PARENT_PATH = "ALL.Entity"

OWN_PROPERTIES: dict[str, Any] = {
    "gender": {"value": "any", "dataType": "string", "inherit": True, "display": False},
}


def _update_schema() -> Any:
    """Import the new request schema lazily so each test fails on its own while it is missing."""
    from lang3s.services.domain.ontology.schemas import OntologyConceptUpdate

    return OntologyConceptUpdate


def _concept_model(*, mappings: tuple[str, ...] = ("ner:person", "gliner:human")) -> OntologyModel:
    model = OntologyModel(
        id=CONCEPT_ID,
        name="Person",
        parent_id=1,
        description="A person",
        color="BLUE",
        path=Ltree(CONCEPT_PATH),
        properties={k: dict(v) for k, v in OWN_PROPERTIES.items()},
    )
    model.mappings = [
        AnnotationOntologyMappingModel(id=i + 1, mapping=m, ontology_id=CONCEPT_ID) for i, m in enumerate(mappings)
    ]
    return model


def _mapping_strings(model: OntologyModel) -> list[str]:
    return [m.mapping for m in model.mappings]


def _entry(**overrides: Any) -> IsolatedOntologyEntry:
    data: dict[str, Any] = {
        "id": CONCEPT_ID,
        "name": "Person",
        "path": CONCEPT_PATH,
        "description": "A person",
        "color": "TEAL",
        "parent_id": 1,
        "mappings": ["ner:person"],
        "properties": OWN_PROPERTIES,
    }
    data.update(overrides)
    return IsolatedOntologyEntry(**data)


def _session() -> AsyncMock:
    session = AsyncMock()
    session.add = MagicMock()
    session.add_all = MagicMock()
    return session


def _compiled_sql(stmt: Any) -> str:
    from sqlalchemy.dialects import postgresql

    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


# --------------------------------------------------------------------------------------------------------------------
# OntologyConceptUpdate schema (criterion 2)
# --------------------------------------------------------------------------------------------------------------------


def test_criterion_2_update_schema_all_fields_are_optional_and_tracks_supplied_fields():
    schema = _update_schema()
    empty = schema()
    assert empty.model_fields_set == set()

    only_color = schema(color="TEAL")
    assert only_color.color == "TEAL"
    assert only_color.model_fields_set == {"color"}


@pytest.mark.parametrize("color", COLOR_NAMES)
def test_criterion_2_update_schema_accepts_every_backend_color_name(color: str):
    assert _update_schema()(color=color).color == color


@pytest.mark.parametrize("color", ["SKY", "blue", "", "dodger-blue", "NOT_A_COLOR"])
def test_criterion_2_update_schema_rejects_colors_outside_color_names(color: str):
    with pytest.raises(ValidationError):
        _update_schema()(color=color)


@pytest.mark.parametrize(
    "prop",
    [
        {"value": "text", "dataType": "string"},
        {"value": True, "dataType": "boolean"},
        {"value": False, "dataType": "boolean"},
        {"value": 3, "dataType": "number"},
        {"value": 2.5, "dataType": "number"},
        {"value": "single", "dataType": "metadata"},
        {"value": ["a", "b"], "dataType": "metadata"},
    ],
    ids=["string", "bool-true", "bool-false", "int", "float", "metadata-str", "metadata-list"],
)
def test_criterion_2_update_schema_accepts_values_matching_their_data_type(prop: dict[str, Any]):
    item = _update_schema()(properties={"p": prop})
    assert item.properties["p"].value == prop["value"]
    assert item.properties["p"].dataType == prop["dataType"]


@pytest.mark.parametrize(
    "prop",
    [
        {"value": "abc", "dataType": "number"},
        {"value": True, "dataType": "number"},
        {"value": "yes", "dataType": "boolean"},
        {"value": 1, "dataType": "boolean"},
        {"value": 5, "dataType": "string"},
        {"value": True, "dataType": "string"},
        {"value": ["a"], "dataType": "string"},
        {"value": 5, "dataType": "metadata"},
        {"value": "x", "dataType": "date"},
        {"dataType": "string"},
    ],
    ids=[
        "number-str",
        "number-bool",
        "boolean-str",
        "boolean-int",
        "string-int",
        "string-bool",
        "string-list",
        "metadata-int",
        "unknown-type",
        "missing-value",
    ],
)
def test_criterion_2_update_schema_rejects_values_not_matching_their_data_type(prop: dict[str, Any]):
    with pytest.raises(ValidationError):
        _update_schema()(properties={"p": prop})


@pytest.mark.parametrize("key", ["", "   ", "k" * 65], ids=["empty", "blank", "too-long"])
def test_criterion_2_update_schema_rejects_bad_property_keys(key: str):
    with pytest.raises(ValidationError):
        _update_schema()(properties={key: {"value": "x", "dataType": "string"}})


def test_criterion_2_update_schema_property_key_and_count_limits():
    schema = _update_schema()
    prop = {"value": "x", "dataType": "string"}
    assert "k" * 64 in schema(properties={"k" * 64: prop}).properties
    assert len(schema(properties={f"p{i}": prop for i in range(64)}).properties) == 64
    with pytest.raises(ValidationError):
        schema(properties={f"p{i}": prop for i in range(65)})


def test_criterion_2_update_schema_normalises_and_dedupes_mappings():
    item = _update_schema()(mapping=["  NER:Person  ", "ner:person", "GLiNER:Human", "gliner:human"])
    assert item.mapping == ["ner:person", "gliner:human"]


@pytest.mark.parametrize("mapping", [":x", "x:", "nocolon", "  ", "", "  :x", "x:   "])
def test_criterion_2_update_schema_rejects_malformed_mappings(mapping: str):
    with pytest.raises(ValidationError):
        _update_schema()(mapping=["ner:person", mapping])


def test_criterion_2_update_schema_mapping_count_limit():
    schema = _update_schema()
    assert len(schema(mapping=[f"t:v{i}" for i in range(64)]).mapping) == 64
    with pytest.raises(ValidationError):
        schema(mapping=[f"t:v{i}" for i in range(65)])


# --------------------------------------------------------------------------------------------------------------------
# OntologyRepository.update_concept (criterion 2)
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_criterion_2_update_concept_color_only_leaves_properties_and_mappings_untouched():
    schema = _update_schema()
    session = _session()
    concept = _concept_model()
    original_mapping_objects = list(concept.mappings)
    session.get.return_value = concept
    session.scalar.return_value = None

    order: list[str] = []
    session.commit.side_effect = lambda *_a, **_kw: order.append("commit")
    session.refresh.side_effect = lambda *_a, **_kw: order.append("refresh")

    result = await OntologyRepository(session).update_concept(CONCEPT_ID, schema(color="TEAL"))

    assert concept.color == "TEAL"
    assert concept.properties == OWN_PROPERTIES
    assert concept.mappings == original_mapping_objects
    assert _mapping_strings(concept) == ["ner:person", "gliner:human"]
    assert order == ["commit", "refresh"]
    session.rollback.assert_not_awaited()

    assert isinstance(result, IsolatedOntologyEntry)
    assert result.id == CONCEPT_ID
    assert result.color == "TEAL"
    assert result.path == CONCEPT_PATH
    assert [m.mapping for m in result.mappings] == ["ner:person", "gliner:human"]
    assert set(result.properties) == {"gender"}


@pytest.mark.anyio
async def test_criterion_2_update_concept_loads_the_concept_with_a_row_lock():
    schema = _update_schema()
    session = _session()
    session.get.return_value = _concept_model()
    session.scalar.return_value = None

    await OntologyRepository(session).update_concept(CONCEPT_ID, schema(color="TEAL"))

    session.get.assert_awaited_once_with(OntologyModel, CONCEPT_ID, with_for_update=True)


@pytest.mark.anyio
async def test_criterion_2_update_concept_properties_only_stores_own_properties_without_defined_by():
    schema = _update_schema()
    session = _session()
    concept = _concept_model()
    session.get.return_value = concept
    session.scalar.return_value = None

    data = schema(
        properties={
            "plain": {"value": "x", "dataType": "string"},
            "self": {"value": 3, "dataType": "number", "inherit": True, "definedBy": CONCEPT_PATH},
            "inherited": {"value": True, "dataType": "boolean", "inherit": True, "definedBy": PARENT_PATH},
        }
    )
    result = await OntologyRepository(session).update_concept(CONCEPT_ID, data)

    assert concept.properties == {
        "plain": {"value": "x", "dataType": "string", "inherit": False, "display": False},
        "self": {"value": 3, "dataType": "number", "inherit": True, "display": False},
    }
    assert "inherited" not in concept.properties
    for stored in concept.properties.values():
        assert "definedBy" not in stored
    # Fields left out are untouched.
    assert concept.color == "BLUE"
    assert _mapping_strings(concept) == ["ner:person", "gliner:human"]
    session.commit.assert_awaited_once()
    assert set(result.properties) == {"plain", "self"}


@pytest.mark.anyio
async def test_criterion_2_update_concept_empty_properties_clears_own_properties():
    schema = _update_schema()
    session = _session()
    concept = _concept_model()
    session.get.return_value = concept
    session.scalar.return_value = None

    await OntologyRepository(session).update_concept(CONCEPT_ID, schema(properties={}))

    assert concept.properties == {}
    session.commit.assert_awaited_once()


@pytest.mark.anyio
async def test_criterion_2_update_concept_mapping_only_replaces_the_mappings():
    schema = _update_schema()
    session = _session()
    concept = _concept_model()
    session.get.return_value = concept
    session.scalar.return_value = None  # no other concept owns these mappings

    result = await OntologyRepository(session).update_concept(
        CONCEPT_ID, schema(mapping=["ner:person", "spacy:PERSON", "Custom:Human"])
    )

    assert sorted(_mapping_strings(concept)) == sorted(["ner:person", "spacy:person", "custom:human"])
    assert "gliner:human" not in _mapping_strings(concept)
    assert concept.color == "BLUE"
    assert concept.properties == OWN_PROPERTIES
    session.commit.assert_awaited_once()
    assert sorted(m.mapping for m in result.mappings) == sorted(["ner:person", "spacy:person", "custom:human"])


@pytest.mark.anyio
async def test_criterion_2_update_concept_empty_mapping_list_removes_all_mappings():
    schema = _update_schema()
    session = _session()
    concept = _concept_model()
    session.get.return_value = concept
    session.scalar.return_value = None

    await OntologyRepository(session).update_concept(CONCEPT_ID, schema(mapping=[]))

    assert _mapping_strings(concept) == []
    session.commit.assert_awaited_once()


@pytest.mark.anyio
async def test_criterion_2_update_concept_all_fields_at_once():
    schema = _update_schema()
    session = _session()
    concept = _concept_model()
    session.get.return_value = concept
    session.scalar.return_value = None

    await OntologyRepository(session).update_concept(
        CONCEPT_ID,
        schema(color="ROSE", properties={"n": {"value": 1, "dataType": "number"}}, mapping=["a:b"]),
    )

    assert concept.color == "ROSE"
    assert concept.properties == {"n": {"value": 1, "dataType": "number", "inherit": False, "display": False}}
    assert _mapping_strings(concept) == ["a:b"]
    session.commit.assert_awaited_once()


@pytest.mark.anyio
async def test_criterion_2_update_unknown_concept_raises_not_found_and_writes_nothing():
    schema = _update_schema()
    session = _session()
    session.get.return_value = None
    session.scalar.return_value = None

    with pytest.raises(NotFoundException):
        await OntologyRepository(session).update_concept(404, schema(color="TEAL", mapping=["a:b"]))

    session.add.assert_not_called()
    session.add_all.assert_not_called()
    session.commit.assert_not_awaited()
    session.refresh.assert_not_awaited()


@pytest.mark.anyio
async def test_criterion_2_update_concept_mapping_owned_by_another_concept_raises_conflict_and_changes_nothing():
    schema = _update_schema()
    session = _session()
    concept = _concept_model()
    original_mapping_objects = list(concept.mappings)
    session.get.return_value = concept
    session.scalar.return_value = "spacy:person"  # some other concept already owns this mapping

    with pytest.raises(ConflictException):
        await OntologyRepository(session).update_concept(
            CONCEPT_ID,
            schema(
                color="TEAL",
                properties={"plain": {"value": "x", "dataType": "string"}},
                mapping=["ner:person", "spacy:person"],
            ),
        )

    assert concept.color == "BLUE"
    assert concept.properties == OWN_PROPERTIES
    assert concept.mappings == original_mapping_objects
    assert _mapping_strings(concept) == ["ner:person", "gliner:human"]
    session.add.assert_not_called()
    session.add_all.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.anyio
async def test_criterion_2_update_concept_mapping_conflict_query_filters_on_mapping_and_other_concepts():
    schema = _update_schema()
    session = _session()
    session.get.return_value = _concept_model()
    session.scalar.return_value = None

    await OntologyRepository(session).update_concept(CONCEPT_ID, schema(mapping=["ner:person", "spacy:person"]))

    sqls = [_compiled_sql(call.args[0]) for call in session.scalar.await_args_list]
    conflict = [s for s in sqls if "annotation_ontology_mappings" in s]
    assert len(conflict) == 1, sqls
    sql = conflict[0]
    where = sql.split("WHERE", 1)[1] if "WHERE" in sql else ""
    assert "annotation_ontology_mappings.mapping IN (" in where
    assert "'ner:person'" in where
    assert "'spacy:person'" in where
    assert f"annotation_ontology_mappings.ontology_id != {CONCEPT_ID}" in where


@pytest.mark.anyio
async def test_criterion_2_update_concept_integrity_error_on_commit_rolls_back_and_raises_conflict():
    schema = _update_schema()
    session = _session()
    session.get.return_value = _concept_model()
    session.scalar.return_value = None
    session.commit.side_effect = IntegrityError("stmt", {}, Exception("duplicate key value violates unique"))

    with pytest.raises(ConflictException):
        await OntologyRepository(session).update_concept(CONCEPT_ID, schema(mapping=["a:b"]))

    session.rollback.assert_awaited_once()
    session.refresh.assert_not_awaited()


# --------------------------------------------------------------------------------------------------------------------
# PATCH /ontology/concepts/{concept_id} (criteria 1, 2, 6)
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


def _sent_update(repo: AsyncMock) -> tuple[int, Any]:
    call = repo.update_concept.await_args
    assert call is not None
    concept_id = call.args[0] if call.args else call.kwargs["concept_id"]
    data = call.args[1] if len(call.args) > 1 else call.kwargs["data"]
    return concept_id, data


@pytest.mark.parametrize("user", [NO_PERMS, OTHER_PERMS], ids=["no-permissions", "other-permissions"])
def test_criterion_1_update_route_returns_403_without_ontology_edit_and_never_touches_repository(user: AuthedUser):
    repo = AsyncMock()
    response = _client(user, repo).patch(f"/ontology/concepts/{CONCEPT_ID}", json={"color": "TEAL"})

    assert response.status_code == 403
    assert response.json()["code"] == 403
    repo.update_concept.assert_not_awaited()


def test_criterion_1_update_route_returns_200_with_the_updated_entry():
    schema = _update_schema()
    repo = AsyncMock()
    repo.update_concept.return_value = _entry(color="TEAL")
    response = _client(EDITOR, repo).patch(f"/ontology/concepts/{CONCEPT_ID}", json={"color": "TEAL"})

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == CONCEPT_ID
    assert body["color"] == "TEAL"
    assert body["path"] == CONCEPT_PATH

    repo.update_concept.assert_awaited_once()
    concept_id, data = _sent_update(repo)
    assert concept_id == CONCEPT_ID
    assert isinstance(data, schema)
    assert data.color == "TEAL"


def test_criterion_2_update_route_passes_only_the_supplied_fields_to_the_repository():
    repo = AsyncMock()
    repo.update_concept.return_value = _entry()
    response = _client(EDITOR, repo).patch(
        f"/ontology/concepts/{CONCEPT_ID}", json={"mapping": ["  NER:Person ", "ner:person"]}
    )

    assert response.status_code == 200
    _, data = _sent_update(repo)
    assert data.model_fields_set == {"mapping"}
    assert data.mapping == ["ner:person"]


def test_criterion_2_update_route_maps_unknown_concept_to_404_error_detail():
    repo = AsyncMock()
    repo.update_concept.side_effect = NotFoundException("Concept not found")
    response = _client(EDITOR, repo).patch("/ontology/concepts/999", json={"color": "TEAL"})

    assert response.status_code == 404
    body = response.json()
    assert body["code"] == 404
    assert isinstance(body["detail"], str)


def test_criterion_2_update_route_maps_mapping_conflict_to_409_error_detail():
    repo = AsyncMock()
    repo.update_concept.side_effect = ConflictException("Mapping is used by another concept")
    response = _client(EDITOR, repo).patch(f"/ontology/concepts/{CONCEPT_ID}", json={"mapping": ["ner:person"]})

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == 409
    assert isinstance(body["detail"], str)


@pytest.mark.parametrize(
    "body",
    [
        {"color": "SKY"},
        {"color": "blue"},
        {"color": ""},
        {"properties": {"p": {"value": "abc", "dataType": "number"}}},
        {"properties": {"p": {"value": "yes", "dataType": "boolean"}}},
        {"properties": {"p": {"value": True, "dataType": "number"}}},
        {"properties": {"p": {"value": "x", "dataType": "date"}}},
        {"properties": {"": {"value": "x", "dataType": "string"}}},
        {"mapping": [":x"]},
        {"mapping": ["x:"]},
        {"mapping": ["nocolon"]},
        {"mapping": ["  "]},
        {"color": "TEAL", "properties": {"p": {"value": "abc", "dataType": "number"}}},
    ],
    ids=[
        "color-alias",
        "color-lowercase",
        "color-empty",
        "number-str",
        "boolean-str",
        "number-bool",
        "unknown-type",
        "empty-key",
        "mapping-no-type",
        "mapping-no-value",
        "mapping-no-colon",
        "mapping-blank",
        "valid-color-invalid-property",
    ],
)
def test_criterion_2_update_route_rejects_invalid_body_with_422_and_changes_nothing(body: dict[str, Any]):
    repo = AsyncMock()
    response = _client(EDITOR, repo).patch(f"/ontology/concepts/{CONCEPT_ID}", json=body)

    assert response.status_code == 422
    repo.update_concept.assert_not_awaited()


def test_criterion_2_update_route_rejects_non_integer_id_with_422():
    repo = AsyncMock()
    response = _client(EDITOR, repo).patch("/ontology/concepts/not-a-number", json={"color": "TEAL"})

    assert response.status_code == 422
    repo.update_concept.assert_not_awaited()


def test_criterion_1_openapi_documents_update_operation_id_and_status_codes():
    spec = _build_app(EDITOR, AsyncMock()).openapi()
    update = spec["paths"]["/ontology/concepts/{concept_id}"]["patch"]

    assert update["operationId"] == "ontologyUpdateConcept"
    for code in ("200", "403", "404", "409", "422"):
        assert code in update["responses"], code
    body_ref = update["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    assert body_ref.endswith("/OntologyConceptUpdate")


# --------------------------------------------------------------------------------------------------------------------
# Review fixes (criterion 2): own properties, explicit nulls, mapping normalisation, non-finite numbers,
# kept mapping rows, no needless conflict query, and the advisory lock around the conflict check.
# --------------------------------------------------------------------------------------------------------------------


def _root_model() -> OntologyModel:
    model = OntologyModel(
        id=1,
        name="ALL",
        parent_id=None,
        description="ALL",
        color="RED",
        path=Ltree("ALL"),
        properties={},
    )
    model.mappings = []
    return model


def _sql_of(stmt: Any) -> str:
    """Compiled SQL for a ``select``/``text`` statement, falling back to ``str`` if literal binds cannot render."""
    try:
        return _compiled_sql(stmt)
    except Exception:  # noqa: BLE001 - only used to describe the statement in assertions
        return str(stmt)


def _recording_session() -> tuple[AsyncMock, list[str]]:
    """A session whose ``execute`` and ``scalar`` calls are recorded, in order, as compiled SQL."""
    session = _session()
    statements: list[str] = []

    async def _scalar(stmt: Any, *_a: Any, **_kw: Any) -> Any:
        statements.append(_sql_of(stmt))
        return None

    async def _execute(stmt: Any, *_a: Any, **_kw: Any) -> Any:
        statements.append(_sql_of(stmt))
        return MagicMock()

    session.scalar.side_effect = _scalar
    session.execute.side_effect = _execute
    return session, statements


def _is_lock(sql: str) -> bool:
    return "pg_advisory_xact_lock" in sql


def _is_conflict_query(sql: str) -> bool:
    return "annotation_ontology_mappings" in sql and not _is_lock(sql)


@pytest.mark.anyio
async def test_criterion_2_update_concept_property_with_empty_defined_by_is_stored_as_own():
    schema = _update_schema()
    session = _session()
    concept = _concept_model()
    session.get.return_value = concept
    session.scalar.return_value = None

    data = schema(
        properties={
            "fresh": {"value": "x", "dataType": "string", "definedBy": ""},
            "inherited": {"value": True, "dataType": "boolean", "inherit": True, "definedBy": PARENT_PATH},
        }
    )
    result = await OntologyRepository(session).update_concept(CONCEPT_ID, data)

    assert concept.properties == {"fresh": {"value": "x", "dataType": "string", "inherit": False, "display": False}}
    assert "definedBy" not in concept.properties["fresh"]
    assert set(result.properties) == {"fresh"}


@pytest.mark.anyio
async def test_criterion_2_update_root_concept_properties_stores_its_own_properties():
    schema = _update_schema()
    session = _session()
    root = _root_model()
    session.get.return_value = root
    session.scalar.return_value = None

    data = schema(
        properties={
            "plain": {"value": "x", "dataType": "string"},
            "empty": {"value": 2, "dataType": "number", "definedBy": ""},
            "self": {"value": True, "dataType": "boolean", "inherit": True, "definedBy": "ALL"},
        }
    )
    result = await OntologyRepository(session).update_concept(1, data)

    assert root.properties == {
        "plain": {"value": "x", "dataType": "string", "inherit": False, "display": False},
        "empty": {"value": 2, "dataType": "number", "inherit": False, "display": False},
        "self": {"value": True, "dataType": "boolean", "inherit": True, "display": False},
    }
    for stored in root.properties.values():
        assert "definedBy" not in stored
    session.commit.assert_awaited_once()
    assert set(result.properties) == {"plain", "empty", "self"}


@pytest.mark.parametrize("field", ["color", "properties", "mapping"])
def test_criterion_2_update_schema_rejects_explicit_null(field: str):
    with pytest.raises(ValidationError):
        _update_schema()(**{field: None})


@pytest.mark.parametrize("field", ["color", "properties", "mapping"])
def test_criterion_2_update_route_rejects_explicit_null_with_422_and_changes_nothing(field: str):
    repo = AsyncMock()
    repo.update_concept.return_value = _entry()
    response = _client(EDITOR, repo).patch(f"/ontology/concepts/{CONCEPT_ID}", json={field: None})

    assert response.status_code == 422
    repo.update_concept.assert_not_awaited()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ner : person", "ner:person"),
        (" NER :  Person ", "ner:person"),
        ("ner\t:\tperson", "ner:person"),
        ("a : b:c", "a:b:c"),
    ],
    ids=["spaced", "spaced-upper", "tabs", "colon-in-value"],
)
def test_criterion_2_update_schema_trims_each_side_of_the_first_colon(raw: str, expected: str):
    assert _update_schema()(mapping=[raw]).mapping == [expected]


def test_criterion_2_update_schema_dedupes_mappings_after_trimming_around_the_colon():
    item = _update_schema()(mapping=["ner : person", " NER :  Person ", "ner:person", "gliner : human"])
    assert item.mapping == ["ner:person", "gliner:human"]


def test_criterion_2_update_route_normalises_spaced_mappings():
    repo = AsyncMock()
    repo.update_concept.return_value = _entry()
    response = _client(EDITOR, repo).patch(
        f"/ontology/concepts/{CONCEPT_ID}", json={"mapping": [" NER :  Person ", "ner:person"]}
    )

    assert response.status_code == 200
    _, data = _sent_update(repo)
    assert data.mapping == ["ner:person"]


@pytest.mark.anyio
async def test_criterion_2_update_concept_conflict_query_uses_the_normalised_mapping():
    schema = _update_schema()
    session = _session()
    session.get.return_value = _concept_model()
    session.scalar.return_value = None

    await OntologyRepository(session).update_concept(CONCEPT_ID, schema(mapping=["spacy : PERSON", " NER :  Person "]))

    sqls = [_compiled_sql(call.args[0]) for call in session.scalar.await_args_list]
    conflict = [s for s in sqls if _is_conflict_query(s)]
    assert len(conflict) == 1, sqls
    where = conflict[0].split("WHERE", 1)[1]
    assert "'spacy:person'" in where
    assert "'ner:person'" in where
    assert "'spacy : person'" not in where
    assert "' ner :  person '" not in where


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")], ids=["nan", "inf", "-inf"])
def test_criterion_2_update_schema_rejects_non_finite_numbers(value: float):
    with pytest.raises(ValidationError):
        _update_schema()(properties={"p": {"value": value, "dataType": "number"}})


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_criterion_2_update_route_rejects_non_finite_numbers_with_422(literal: str):
    repo = AsyncMock()
    repo.update_concept.return_value = _entry()
    content = '{"properties": {"p": {"value": %s, "dataType": "number"}}}' % literal
    response = _client(EDITOR, repo).patch(
        f"/ontology/concepts/{CONCEPT_ID}",
        content=content,
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    repo.update_concept.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("kept_input", ["ner:person", "NER : Person"], ids=["exact", "needs-normalising"])
async def test_criterion_2_update_concept_keeps_the_same_row_for_a_kept_mapping(kept_input: str):
    schema = _update_schema()
    session = _session()
    concept = _concept_model()
    kept = concept.mappings[0]
    assert kept.mapping == "ner:person"
    session.get.return_value = concept
    session.scalar.return_value = None

    await OntologyRepository(session).update_concept(CONCEPT_ID, schema(mapping=["spacy:person", kept_input]))

    by_value = {m.mapping: m for m in concept.mappings}
    assert set(by_value) == {"ner:person", "spacy:person"}
    assert by_value["ner:person"] is kept
    assert by_value["spacy:person"] is not kept


@pytest.mark.anyio
@pytest.mark.parametrize(
    "update",
    [
        {"color": "TEAL"},
        {"properties": {"plain": {"value": "x", "dataType": "string"}}},
        {"mapping": []},
    ],
    ids=["color-only", "properties-only", "empty-mapping"],
)
async def test_criterion_2_update_concept_runs_no_conflict_query_without_mappings(update: dict[str, Any]):
    schema = _update_schema()
    session, statements = _recording_session()
    session.get.return_value = _concept_model()

    await OntologyRepository(session).update_concept(CONCEPT_ID, schema(**update))

    session.scalar.assert_not_awaited()
    assert [s for s in statements if _is_conflict_query(s)] == []
    session.commit.assert_awaited_once()


@pytest.mark.anyio
async def test_criterion_2_update_concept_takes_an_advisory_lock_before_the_conflict_query():
    schema = _update_schema()
    session, statements = _recording_session()
    session.get.return_value = _concept_model()

    await OntologyRepository(session).update_concept(CONCEPT_ID, schema(mapping=["ner:person", "spacy:person"]))

    lock_positions = [i for i, s in enumerate(statements) if _is_lock(s)]
    conflict_positions = [i for i, s in enumerate(statements) if _is_conflict_query(s)]
    assert lock_positions, statements
    assert len(conflict_positions) == 1, statements
    assert lock_positions[0] < conflict_positions[0], statements
    session.commit.assert_awaited_once()


@pytest.mark.anyio
async def test_criterion_2_update_concept_conflict_still_raises_after_taking_the_lock():
    schema = _update_schema()
    session, statements = _recording_session()
    concept = _concept_model()
    session.get.return_value = concept

    async def _scalar(stmt: Any, *_a: Any, **_kw: Any) -> Any:
        sql = _sql_of(stmt)
        statements.append(sql)
        return "spacy:person" if _is_conflict_query(sql) else None

    session.scalar.side_effect = _scalar

    with pytest.raises(ConflictException):
        await OntologyRepository(session).update_concept(CONCEPT_ID, schema(mapping=["spacy:person"]))

    assert any(_is_lock(s) for s in statements), statements
    assert _mapping_strings(concept) == ["ner:person", "gliner:human"]
    session.commit.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "update",
    [{"color": "TEAL"}, {"properties": {"plain": {"value": "x", "dataType": "string"}}}],
    ids=["color-only", "properties-only"],
)
async def test_criterion_2_update_concept_takes_no_advisory_lock_when_mapping_is_omitted(update: dict[str, Any]):
    schema = _update_schema()
    session, statements = _recording_session()
    session.get.return_value = _concept_model()

    await OntologyRepository(session).update_concept(CONCEPT_ID, schema(**update))

    assert [s for s in statements if _is_lock(s)] == []
    session.execute.assert_not_awaited()


def test_story_158_patch_include_in_kb_persists_and_is_reflected_by_db_ontology_provider(
    monkeypatch: pytest.MonkeyPatch,
):
    """Story 158, criterion 5: editing includeInKb via PATCH persists and is reflected by db_ontology_provider()."""
    from contextlib import contextmanager

    from lang3s.services.domain.ontology import repository as repo_module

    include_true = {"value": True, "dataType": "boolean", "inherit": True, "display": True}
    include_false = {"value": False, "dataType": "boolean", "inherit": True, "display": True}

    rows: dict[int, OntologyModel] = {
        1: OntologyModel(
            id=1, name="ALL", parent_id=None, description="ALL", color="RED", path=Ltree("ALL"), properties={}
        ),
        2: OntologyModel(
            id=2,
            name="Entity",
            parent_id=1,
            description="Entity",
            color="BLUE",
            path=Ltree("ALL.Entity"),
            properties={"includeInKb": dict(include_false)},
        ),
        3: OntologyModel(
            id=3,
            name="Social_And_Collective",
            parent_id=2,
            description="Social",
            color="GREEN",
            path=Ltree("ALL.Entity.Social_And_Collective"),
            properties={"includeInKb": dict(include_true)},
        ),
        4: OntologyModel(
            id=4,
            name="Organization",
            parent_id=3,
            description="Org",
            color="TEAL",
            path=Ltree("ALL.Entity.Social_And_Collective.Organization"),
            properties={},
        ),
        5: OntologyModel(
            id=5,
            name="NORP",
            parent_id=3,
            description="NORP",
            color="AMBER",
            path=Ltree("ALL.Entity.Social_And_Collective.NORP"),
            properties={},
        ),
        6: OntologyModel(
            id=6,
            name="Nationality",
            parent_id=5,
            description="Nationality",
            color="ROSE",
            path=Ltree("ALL.Entity.Social_And_Collective.NORP.Nationality"),
            properties={},
        ),
    }
    for row in rows.values():
        row.mappings = []

    async_session = _session()
    async_session.get.side_effect = lambda _model, concept_id, **_kw: rows.get(concept_id)
    async_session.scalar.return_value = None

    repo = OntologyRepository(async_session)
    client = _client(EDITOR, repo)  # type: ignore[arg-type]

    @contextmanager
    def _fake_sync_db_session():
        sync_sess = MagicMock()
        sync_sess.scalars.return_value.all.return_value = list(rows.values())
        yield sync_sess

    monkeypatch.setattr(repo_module, "sync_db_session", _fake_sync_db_session)

    # Before PATCH, NORP and Nationality inherit includeInKb=True from Social_And_Collective.
    before = repo_module.db_ontology_provider()
    assert before.is_kb_eligible("NORP") is True
    assert before.is_kb_eligible("Nationality") is True
    assert before.is_kb_eligible("Organization") is True

    # PATCH NORP to set includeInKb=False (including an inherited property that should be stripped).
    response = client.patch(
        "/ontology/concepts/5",
        json={
            "properties": {
                "includeInKb": {
                    "value": False,
                    "dataType": "boolean",
                    "inherit": True,
                    "display": True,
                }
            }
        },
    )
    assert response.status_code == 200
    assert rows[5].properties == {"includeInKb": include_false}

    # db_ontology_provider() now reflects the override for NORP and its child, while sibling Organization stays True.
    after = repo_module.db_ontology_provider()
    assert after.is_kb_eligible("NORP") is False
    assert after.is_kb_eligible("Nationality") is False
    assert after.is_kb_eligible("ALL.Entity.Social_And_Collective.NORP.Nationality") is False
    assert after.is_kb_eligible("Organization") is True
    assert after.is_kb_eligible("Social_And_Collective") is True
