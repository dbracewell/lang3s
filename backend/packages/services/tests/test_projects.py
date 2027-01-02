"""Story 211-project-api: save the criteria of a search as a project, and find their examples again.

Every request goes through the real app, router and repository, on the SQLite database of ``project_standins``.

Ids get stale as they do in production: a KB rebuild or a new annotation deletes rows and inserts others.
"""

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.environment import EnvironmentContext
from alembic.script import ScriptDirectory
from project_standins import (
    ALL_ACTIONS,
    INT4_MAX,
    URL,
    Api,
    Json,
    install,
    refuse_what_postgres_refuses,
    sqlite_engine,
    without_indexes,
)
from sqlalchemy import event

from lang3s.services.apps.main import app as main_app
from lang3s.services.common.base_model import Base
from lang3s.services.common.security import require_auth
from lang3s.services.common.text_models import DocumentModel

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"
LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)

ORGANIZATION = "ALL.Entity.Organization"
FOOD = "ALL.Entity.Food"


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Iterator[Api]:
    """An API without projects. The names and texts of the examples that can be saved are not unique."""
    engine = sqlite_engine()
    without_indexes().create_all(engine)
    event.listen(engine, "before_cursor_execute", refuse_what_postgres_refuses)
    api = Api(engine)
    install(api, monkeypatch)
    api.add_topic(1, "Energy")
    api.add_topic(2, "Energy")
    api.rebuild_kb((1, "Apple", ORGANIZATION, 3), (2, "Apple", FOOD, 9))
    api.add_document("doc-1", "Budget report", ("s-1", "Taxes rise."), ("s-2", "Spending falls."))
    api.add_document("doc-2", "Trade report", ("s-3", "Taxes rise."))
    api.add_document("doc-3", "Mentions")
    api.annotate("doc-3", ("m-1", "Taxes rise."), type_="PERSON")
    yield api
    engine.dispose()


def _text(q: str, **other: Any) -> Json:
    return {"type": "text", "q": q, **other}


def _topic(name: str, **other: Any) -> Json:
    return {"type": "topic", "name": name, **other}


def _entity(entity_id: int, **other: Any) -> Json:
    return {"type": "kb_entity", "kb_entity_id": entity_id, **other}


def _like_document(document_id: str, **other: Any) -> Json:
    return {"type": "similar_document", "document_id": document_id, **other}


def _like_sentence(sentence_id: str, **other: Any) -> Json:
    return {"type": "similar_sentence", "sentence_id": sentence_id, **other}


def _shown(criterion: Json, name: str, *, missing: bool = False, **other: Any) -> Json:
    """``criterion`` as a project returns it."""
    return {"required": False, **criterion, "name": name, "missing": missing, **other}


# ---------------------------------------------------------------------------------------------------------------------
# Creating, reading and listing
# ---------------------------------------------------------------------------------------------------------------------


def test_the_operations_have_the_names_that_the_client_is_generated_from():
    paths = main_app.openapi()["paths"]

    operations = {
        f"{method} {path}": operation["operationId"]
        for path, methods in paths.items()
        if path.startswith(URL)
        for method, operation in methods.items()
    }
    assert operations == {
        "post /projects": "projectsCreate",
        "get /projects": "projectsList",
        "get /projects/{project_id}": "projectsGet",
        "patch /projects/{project_id}": "projectsUpdate",
        "delete /projects/{project_id}": "projectsDelete",
        "put /projects/{project_id}/documents": "projectsSetDocuments",
        "get /projects/{project_id}/documents": "projectsListDocuments",
        "get /projects/{project_id}/matches": "projectsListMatches",
        "put /projects/{project_id}/matches": "projectsSetMatches",
    }


def test_a_project_returns_its_criteria_as_saved_with_their_names(api: Api):
    created = api.create(
        _like_sentence("s-3"),
        _text("tax OR budget", mode="semantic", required=True),
        _entity(2),
        _topic("Energy", required=True),
        _entity(1, required=True),
        _like_document("doc-1"),
        _text("budget"),
        _like_sentence("s-1", required=True),
        name="  Taxes  ",
        description="What rises?",
    )

    summary = {
        "id": str(UUID(created["id"])),
        "name": "  Taxes  ",  # Not trimmed.
        "description": "What rises?",
        "created_at": created["created_at"],
        "updated_at": created["updated_at"],
        "criteria_count": 8,
        "selected_count": 0,
        "rejected_count": 0,
    }
    assert created == {
        **summary,
        "criteria": [
            _shown(_like_sentence("s-3"), "Taxes rise.", document_id="doc-2"),
            _shown(_text("tax OR budget", mode="semantic", required=True), "tax OR budget"),
            _shown(_entity(2), "Apple"),
            _shown(_topic("Energy", required=True), "Energy"),
            _shown(_entity(1, required=True), "Apple"),
            _shown(_like_document("doc-1"), "Budget report"),
            _shown(_text("budget", mode="hybrid"), "budget"),
            _shown(_like_sentence("s-1", required=True), "Taxes rise.", document_id="doc-1"),
        ],
    }
    # Reading needs no permission.
    api.actions = ()
    assert api.get(created) == created
    assert api.send("GET")["items"] == [summary]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param({"name": "é"}, {"name": "é", "description": "", "criteria_count": 1}, id="shortest"),
        pytest.param(
            {"name": "é" * 100, "description": "é" * 2000, "criteria": [_text("tax")] * 20},
            {"name": "é" * 100, "description": "é" * 2000, "criteria_count": 20},
            id="longest",
        ),
    ],
)
def test_the_limits_of_a_project_are_inclusive(api: Api, body: Json, expected: Json):
    created = api.send("POST", body={"criteria": [_text("tax")], **body}, status=201)

    assert expected.items() <= api.get(created).items()


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"name": ""}, id="empty name"),
        pytest.param({"name": " \t\n"}, id="whitespace name"),
        pytest.param({"name": "a" * 101}, id="long name"),
        pytest.param({"name": "Ta\x00xes"}, id="name with NUL"),
        pytest.param({"name": None}, id="null name"),
        pytest.param({"description": "a" * 2001}, id="long description"),
        pytest.param({"description": "a\x00"}, id="description with NUL"),
        pytest.param({"description": None}, id="null description"),
        pytest.param({"criteria": []}, id="no criteria"),
        pytest.param({"criteria": [_text("tax")] * 21}, id="too many criteria"),
        pytest.param({"criteria": None}, id="null criteria"),
        # Search reads NUL as a space, but Postgres cannot store it.
        pytest.param({"criteria": [_text("tax\x00budget")]}, id="text with NUL"),
        pytest.param({"criteria": [_topic("Ener\x00gy")]}, id="topic with NUL"),
        pytest.param({"criteria": [_like_document("doc-1\x00")]}, id="document with NUL"),
        pytest.param({"criteria": [_like_sentence("s-1\x00")]}, id="sentence with NUL"),
        pytest.param({"criteria": [_entity(INT4_MAX + 1)]}, id="entity above int4"),
        pytest.param({"criteria": [_entity(-INT4_MAX - 2)]}, id="entity below int4"),
    ],
)
def test_invalid_fields_are_refused_and_change_nothing(api: Api, fields: Json):
    project = api.create()
    before = api.stored()

    created = api.send("POST", body={"name": "New", "criteria": [_text("tax")], **fields}, status=422)
    # The valid fields of the request must not be saved either.
    updated = api.patch(project, {"name": "New", "description": "New", **fields}, status=422)

    assert created["code"] == updated["code"] == 422
    assert api.stored() == before


@pytest.mark.parametrize("field", ["name", "criteria"])
def test_a_new_project_needs_a_name_and_criteria(api: Api, field: str):
    body = {"name": "Taxes", "criteria": [_text("tax")]}
    del body[field]

    assert field in api.send("POST", body=body, status=422)["detail"]
    assert api.stored() == []


@pytest.mark.parametrize(
    "criterion",
    [
        pytest.param(_entity(99), id="entity"),
        pytest.param(_topic("energy"), id="topic"),
        pytest.param(_like_document("doc-9"), id="document"),
        pytest.param(_like_sentence("s-9"), id="sentence"),
        pytest.param(_like_sentence("m-1"), id="annotation that is not a sentence"),
        pytest.param({**_entity(99), "name": "Apple", "missing": True}, id="claimed to be missing"),
        pytest.param(_text('"tax'), id="syntax error"),
    ],
)
def test_a_criterion_that_cannot_be_used_is_refused_with_its_position(api: Api, criterion: Json):
    project = api.create()
    before = api.stored()
    criteria = [_text("tax"), criterion, _entity(1)]

    for error in (
        api.send("POST", body={"name": "New", "criteria": criteria}, status=422),
        api.patch(project, {"name": "New", "criteria": criteria}, status=422),
    ):
        assert error["code"] == 422
        assert re.match(r"criteria\[1\]: \S", error["detail"])
    assert api.stored() == before


def test_the_list_has_the_most_recently_changed_projects_first(api: Api):
    """The names are all equal. Groups of four changed at the same time, so a group is on two pages of five."""
    projects = [api.create() for _ in range(12)]
    times = {project["id"]: LONG_AGO + timedelta(days=index * 5 % 12 // 4) for index, project in enumerate(projects)}
    for project in projects:
        api.set_time(project, times[project["id"]])
    api.user_id = "user-2"
    api.create()
    api.user_id = "user-1"

    pages = [api.send("GET", cursor=cursor, limit=5) for cursor in (1, 2, 3, 4)]

    ids = [[item["id"] for item in page["items"]] for page in pages]
    expected = sorted(sorted(times), key=times.__getitem__, reverse=True)
    assert ids == [expected[:5], expected[5:10], expected[10:], []]
    assert {(page["total"], page["total_pages"]) for page in pages} == {(12, 3)}
    assert [page["next_cursor"] for page in pages] == [2, 3, None, None]
    assert [page["previous_cursor"] for page in pages[:3]] == [None, 1, 2]


# ---------------------------------------------------------------------------------------------------------------------
# Changing and deleting
# ---------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "changes"),
    [
        pytest.param({"name": "Budget"}, {"name": "Budget"}, id="name"),
        pytest.param({"description": ""}, {"description": ""}, id="description"),
        pytest.param(
            {"criteria": [_entity(1, required=True), _text("budget", mode="keyword")]},
            {
                "criteria": [
                    _shown(_entity(1, required=True), "Apple"),
                    _shown(_text("budget", mode="keyword"), "budget"),
                ],
                "criteria_count": 2,
            },
            id="criteria",
        ),
    ],
)
def test_an_update_changes_only_the_fields_in_it(api: Api, body: Json, changes: Json):
    project = api.create(_like_sentence("s-1"), description="What rises?")
    other = api.create()
    api.set_time(project, LONG_AGO)
    api.set_time(other, LONG_AGO + timedelta(days=1))
    assert api.listed_ids() == [other["id"], project["id"]]

    updated = api.patch(project, body)

    assert updated["updated_at"] > LONG_AGO + timedelta(days=1)
    assert updated == {**project, **changes, "created_at": LONG_AGO, "updated_at": updated["updated_at"]}
    assert api.get(project) == updated
    assert api.listed_ids() == [project["id"], other["id"]]


def test_an_empty_update_changes_nothing(api: Api):
    project = api.create(_entity(1), description="What rises?")
    api.set_time(project, LONG_AGO)
    before = api.stored()

    assert api.patch(project, {}) == {**project, "created_at": LONG_AGO, "updated_at": LONG_AGO}
    assert api.stored() == before


def test_a_deleted_project_is_gone(api: Api):
    project, other = api.create(), api.create()

    assert api.send("DELETE", f"/{project['id']}", status=204) is None

    for method in ("GET", "DELETE"):
        api.send(method, f"/{project['id']}", status=404)
    assert api.listed_ids() == [other["id"]]


# ---------------------------------------------------------------------------------------------------------------------
# Permissions and ownership
# ---------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "action", "status"), [("POST", "create", 201), ("PATCH", "update", 200), ("DELETE", "delete", 204)]
)
def test_each_change_needs_its_own_permission(api: Api, method: str, action: str, status: int):
    project = api.create()
    api.user_id = "user-2"
    foreign = api.create()
    api.user_id = "user-1"
    before = api.stored()
    paths = [""] if method == "POST" else [f"/{id_}" for id_ in (project["id"], foreign["id"], uuid4())]

    api.actions = tuple(each for each in ALL_ACTIONS if each != action)
    # The entity does not exist. Without the permission, the response must not tell.
    unknown = None if method == "DELETE" else {"name": "New", "criteria": [_entity(99)]}
    refusals = [api.send(method, path, unknown, status=403) for path in paths]
    assert all(refusal == refusals[0] for refusal in refusals)
    assert refusals[0]["code"] == 403
    assert api.stored() == before

    api.actions = (action,)
    body = None if method == "DELETE" else {"name": "New", "criteria": [_entity(1)]}
    api.send(method, paths[0], body, status=status)
    assert api.stored() != before


@pytest.mark.parametrize(
    ("method", "body"),
    [
        pytest.param("GET", None, id="read"),
        pytest.param("PATCH", {"name": "Stolen"}, id="update"),
        # Criteria that cannot be used are a 422 only in the user's own projects.
        pytest.param("PATCH", {"criteria": [_entity(99)]}, id="update with unknown entity"),
        pytest.param("PATCH", {"criteria": [_text('"tax')]}, id="update with syntax error"),
        pytest.param("DELETE", None, id="delete"),
    ],
)
def test_a_project_of_another_user_looks_like_one_that_does_not_exist(api: Api, method: str, body: Json | None):
    project = api.create()
    before = api.stored()

    api.user_id = "user-2"
    foreign = api.send(method, f"/{project['id']}", body, status=404)

    assert foreign == api.send(method, f"/{uuid4()}", body, status=404)
    assert foreign["code"] == 404
    listing = api.send("GET")
    assert (listing["items"], listing["total"]) == ([], 0)
    assert api.stored() == before


def test_the_sender_is_always_the_owner(api: Api):
    claims = {"user_id": "user-2", "owner_id": "user-2", "owner": "user-2"}
    project = api.create(**claims)
    api.patch(project, {"name": "Budget", **claims})

    assert api.listed_ids() == [project["id"]]
    api.user_id = "user-2"
    assert api.listed_ids() == []


def test_every_request_needs_a_signed_in_user(api: Api, monkeypatch: pytest.MonkeyPatch):
    path = f"/{api.create()['id']}"
    monkeypatch.delitem(main_app.dependency_overrides, require_auth)

    api.send("POST", body={"name": "New", "criteria": [_text("tax")]}, status=401)
    api.send("PATCH", path, {"name": "New"}, status=401)
    for method, each in (("GET", ""), ("GET", path), ("DELETE", path)):
        api.send(method, each, status=401)


# ---------------------------------------------------------------------------------------------------------------------
# Finding the examples again
# ---------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entities", "expected"),
    [
        pytest.param([(11, "Apple", ORGANIZATION, 1)], (11, "Apple", False), id="new id"),
        pytest.param(
            [
                (11, "Apple", ORGANIZATION, 4),
                (14, "Apple", ORGANIZATION, 9),
                (13, "Apple", ORGANIZATION, 9),
                (12, "Apple", FOOD, 50),
                (10, "Apple Inc.", ORGANIZATION, 60),
            ],
            (13, "Apple", False),
            id="most mentioned, then lowest id",
        ),
        pytest.param(
            [(1, "Apple Inc.", FOOD, 1), (11, "Apple", ORGANIZATION, 50)],
            (1, "Apple Inc.", False),
            id="an id that exists is used whatever it is now",
        ),
        pytest.param([(12, "Apple", FOOD, 50)], (1, "Apple", True), id="other type"),
        pytest.param([(11, "apple", ORGANIZATION, 50)], (1, "Apple", True), id="other name"),
        pytest.param([], (1, "Apple", True), id="empty KB"),
    ],
)
def test_an_entity_is_found_by_name_and_type_after_a_rebuild(
    api: Api, entities: list[tuple[int, str, str, int]], expected: tuple[int, str, bool]
):
    project = api.create(_entity(1, required=True))
    before = api.stored()

    api.rebuild_kb(*entities)

    entity_id, name, missing = expected
    assert api.get(project)["criteria"] == [_shown(_entity(entity_id, required=True), name, missing=missing)]
    # Reading does not save what it finds.
    assert api.stored() == before


@pytest.mark.parametrize(
    ("sentences", "type_", "expected_id"),
    [
        pytest.param([("n-1", "New first."), ("n-2", "Taxes rise.")], "sentence", "n-2", id="new id"),
        pytest.param(
            [("n-1", "New first."), ("n-9", "Taxes rise."), ("n-2", "Taxes rise.")],
            "sentence",
            "n-9",
            id="first in the document",
        ),
        pytest.param([("n-1", "Taxes rise!")], "sentence", None, id="other text"),
        pytest.param([("n-1", "Taxes rise.")], "PERSON", None, id="not a sentence"),
        # doc-2 has the same sentence.
        pytest.param([], "sentence", None, id="only in another document"),
    ],
)
def test_a_sentence_is_found_by_its_text_after_annotating_again(
    api: Api, sentences: list[tuple[str, str]], type_: str, expected_id: str | None
):
    project = api.create(_like_sentence("s-1", required=True))
    before = api.stored()

    api.annotate("doc-1", *sentences, type_=type_)

    criterion = _like_sentence(expected_id or "s-1", required=True)
    assert api.get(project)["criteria"] == [
        _shown(criterion, "Taxes rise.", missing=expected_id is None, document_id="doc-1")
    ]
    assert api.stored() == before


def test_criteria_with_equal_names_each_find_their_own_example(api: Api):
    project = api.create(_entity(1), _like_sentence("s-3"), _entity(2), _like_sentence("s-1"))

    api.rebuild_kb((21, "Apple", ORGANIZATION, 1), (22, "Apple", FOOD, 2))
    api.annotate("doc-1", ("n-1", "Taxes rise."))
    api.annotate("doc-2", ("n-3", "Taxes rise."))

    assert api.get(project)["criteria"] == [
        _shown(_entity(21), "Apple"),
        _shown(_like_sentence("n-3"), "Taxes rise.", document_id="doc-2"),
        _shown(_entity(22), "Apple"),
        _shown(_like_sentence("n-1"), "Taxes rise.", document_id="doc-1"),
    ]


def test_documents_show_their_current_title_and_topics_are_missing_until_they_return(api: Api):
    project = api.create(_like_document("doc-1"), _like_document("doc-2"), _like_sentence("s-3"), _topic("Energy"))

    api.set_title("doc-1", "Budget 2027")
    api.delete_document("doc-2")
    api.delete_topics()

    expected = [
        _shown(_like_document("doc-1"), "Budget 2027"),
        _shown(_like_document("doc-2"), "Trade report", missing=True),
        _shown(_like_sentence("s-3"), "Taxes rise.", missing=True, document_id="doc-2"),
        _shown(_topic("Energy"), "Energy", missing=True),
    ]
    assert api.get(project)["criteria"] == expected
    api.add_topic(7, "Energy")
    assert api.get(project)["criteria"] == [*expected[:3], _shown(_topic("Energy"), "Energy")]


# ---------------------------------------------------------------------------------------------------------------------
# Saving criteria again
# ---------------------------------------------------------------------------------------------------------------------


def test_missing_criteria_can_be_saved_again_and_are_still_found_later(api: Api):
    project = api.create(
        _text("tax"), _entity(1), _topic("Energy"), _like_document("doc-2"), _like_sentence("s-1"), _entity(2)
    )
    api.rebuild_kb((22, "Apple", FOOD, 1))
    api.annotate("doc-1")
    api.delete_document("doc-2")
    api.delete_topics()
    criteria = api.get(project)["criteria"]
    assert [each["missing"] for each in criteria] == [False, True, True, True, True, False]

    # In another order, with another ``required``, and together with a new criterion.
    criteria = [{**each, "required": True} for each in reversed(criteria)]
    sent = [{**each, "name": each["name"] if each["type"] == "topic" else "Forged"} for each in criteria]
    updated = api.patch(project, {"criteria": [*sent, _text("budget")]})

    assert updated["criteria"] == [*criteria, _shown(_text("budget", mode="hybrid"), "budget")]
    assert api.get(project) == updated

    api.rebuild_kb((31, "Apple", ORGANIZATION, 1), (32, "Apple", FOOD, 1), (33, "Forged", ORGANIZATION, 1))
    api.annotate("doc-1", ("n-1", "Forged"), ("n-2", "Taxes rise."))
    assert api.get(project)["criteria"][:5] == [
        _shown(_entity(32, required=True), "Apple"),
        _shown(_like_sentence("n-2", required=True), "Taxes rise.", document_id="doc-1"),
        _shown(_like_document("doc-2", required=True), "Trade report", missing=True),
        _shown(_topic("Energy", required=True), "Energy", missing=True),
        _shown(_entity(31, required=True), "Apple"),
    ]


def test_criteria_can_be_saved_with_the_ids_from_before_a_rebuild(api: Api):
    """A page that was opened before the rebuild still has the old ids."""
    project = api.create(_entity(1), _like_sentence("s-1"))
    api.rebuild_kb((11, "Apple", ORGANIZATION, 1))
    api.annotate("doc-1", ("n-1", "Taxes rise."))

    updated = api.patch(project, {"criteria": project["criteria"]})

    assert updated["criteria"] == [
        _shown(_entity(11), "Apple"),
        _shown(_like_sentence("n-1"), "Taxes rise.", document_id="doc-1"),
    ]
    assert api.get(project) == updated


def test_only_the_project_that_has_a_missing_criterion_can_save_it_again(api: Api):
    project, other = api.create(_text("tax"), _topic("Energy"), _like_sentence("s-3")), api.create()
    api.delete_topics()
    api.delete_document("doc-2")
    missing = api.get(project)["criteria"]

    errors = [
        api.send("POST", body={"name": "New", "criteria": missing}, status=422),
        api.patch(other, {"criteria": missing}, status=422),
        # The same id, but of another type.
        api.patch(project, {"criteria": [_text("tax"), _like_document("Energy")]}, status=422),
        # The document of the missing sentence.
        api.patch(project, {"criteria": [_text("tax"), _like_document("doc-2")]}, status=422),
    ]

    assert all(error["detail"].startswith("criteria[1]: ") for error in errors)


def test_saving_again_stores_the_current_name(api: Api):
    project = api.create(_entity(1))
    api.rebuild_kb((1, "Apple Inc.", ORGANIZATION, 3))

    api.patch(project, {"criteria": api.get(project)["criteria"]})
    api.rebuild_kb((11, "Apple", ORGANIZATION, 9), (12, "Apple Inc.", ORGANIZATION, 3))

    assert api.get(project)["criteria"] == [_shown(_entity(12), "Apple Inc.")]


# ---------------------------------------------------------------------------------------------------------------------
# The migration
# ---------------------------------------------------------------------------------------------------------------------


def _migrate(connection: sa.Connection, revision_id: str, step: str) -> None:
    """Run ``upgrade`` or ``downgrade`` of a migration on its own. The baseline needs Postgres."""
    alembic_config = Config(str(ALEMBIC_INI))
    script = ScriptDirectory.from_config(alembic_config)
    revision = script.get_revision(revision_id)
    assert revision is not None
    with EnvironmentContext(alembic_config, script) as env:
        env.configure(connection=connection)
        with Operations.context(env.get_context()):
            getattr(revision.module, step)()


def _structure(connection: sa.Connection, table: str) -> Any:
    """The columns, keys and indexes of ``table``. Defaults are written differently, so only their presence counts."""
    inspector = sa.inspect(connection)
    columns = {
        each["name"]: (str(each["type"]), each["nullable"], each["default"] is not None)
        for each in inspector.get_columns(table)
    }
    primary_key = inspector.get_pk_constraint(table)["constrained_columns"]
    foreign_keys = {
        tuple(each["constrained_columns"]): (each["referred_table"], each["referred_columns"], each["options"])
        for each in inspector.get_foreign_keys(table)
    }
    indexes = {each["name"]: each["column_names"] for each in inspector.get_indexes(table)}
    return columns, primary_key, foreign_keys, indexes


@pytest.mark.parametrize(
    ("revision_id", "table", "tables_before"),
    [
        ("0015_add_projects", "projects", ["documents"]),
        ("0016_add_project_documents", "project_documents", ["documents", "projects"]),
    ],
)
@pytest.mark.parametrize("is_new_database", [False, True])
def test_the_migration_adds_the_table_of_the_model_and_can_be_reverted(
    revision_id: str, table: str, tables_before: list[str], is_new_database: bool
):
    """In a new database, the baseline has created the table already."""
    engine, model_engine = sqlite_engine(), sqlite_engine()
    tables = without_indexes().tables
    with engine.begin() as connection, model_engine.begin() as model_connection:
        for each in tables_before:
            tables[each].create(connection)
        connection.execute(sa.insert(DocumentModel).values(id="doc-1", title="Budget report"))
        if is_new_database:
            Base.metadata.tables[table].create(connection)

        _migrate(connection, revision_id, "upgrade")
        Base.metadata.tables[table].create(model_connection)
        assert _structure(connection, table) == _structure(model_connection, table)

        _migrate(connection, revision_id, "downgrade")
        assert sorted(sa.inspect(connection).get_table_names()) == tables_before
        assert connection.scalar(sa.select(DocumentModel.title)) == "Budget report"
    engine.dispose()
    model_engine.dispose()
