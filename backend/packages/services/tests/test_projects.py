"""Story 211-project-api: save the criteria of a search as a project, and find their examples again.

Every request goes through the real app, router and repository. Postgres is replaced by an in-memory SQLite database,
which has the tables of all models, and on which a real ``AsyncSession`` runs. The database refuses what would only fail
with Postgres and asyncpg: NUL, integers outside int4, and attributes that are loaded without ``await``.

Ids get stale as they do in production: a KB rebuild or a new annotation deletes rows and inserts others.
"""

import json
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import AbstractContextManager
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
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DataError, MissingGreenlet
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from sqlalchemy.util.concurrency import in_greenlet
from sqlalchemy_utils import LtreeType

from lang3s.core import config
from lang3s.services.apps.main import app as main_app
from lang3s.services.common.base_model import Base
from lang3s.services.common.db import get_db_session
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.common.text_models import DocumentModel, TextAnnotationModel, TextModel
from lang3s.services.db import import_models
from lang3s.services.domain.kb.models import KBEntityModel
from lang3s.services.domain.topic.models import TopicModel

type Json = dict[str, Any]

URL = "/projects"
ALL_ACTIONS = ("create", "update", "delete", "share")
ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"
INT4_MAX = 2**31 - 1
LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)

ORGANIZATION = "ALL.Entity.Organization"
FOOD = "ALL.Entity.Food"


# ---------------------------------------------------------------------------------------------------------------------
# A database without Postgres
# ---------------------------------------------------------------------------------------------------------------------


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_element: Any, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


@compiles(LtreeType, "sqlite")
def _ltree_on_sqlite(_element: Any, _compiler: Any, **_kw: Any) -> str:
    return "TEXT"


@compiles(sa.UUID, "sqlite")
def _uuid_on_sqlite(_element: Any, _compiler: Any, **_kw: Any) -> str:
    # A column of type "UUID" would store an id of only digits as a number.
    return "CHAR(32)"


def _refuse_what_postgres_refuses(
    _connection: Any, _cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool
) -> None:
    if context is not None and context.execution_options.get("is_test_setup"):
        return
    if not in_greenlet():
        raise MissingGreenlet(f"Loaded without await: {statement}")
    for row in parameters if executemany else [parameters]:
        for value in row:
            # JSONB refuses an escaped NUL.
            has_nul = isinstance(value, str) and ("\x00" in value or re.search(r"(?<!\\)(?:\\\\)*\\u0000", value))
            if has_nul or (isinstance(value, int) and not -INT4_MAX - 1 <= value <= INT4_MAX):
                raise DataError(statement, parameters, Exception(f"Postgres refuses {value!r}"))


def _sqlite_engine() -> sa.Engine:
    # TestClient runs the app in another thread, which must see the same in-memory database.
    engine = sa.create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _configure(connection: Any, _record: Any) -> None:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.create_function("gen_random_uuid", 0, lambda: uuid4().hex)
        connection.create_function("jsonb_array_length", 1, lambda value: len(json.loads(value)))

    return engine


def _without_indexes() -> sa.MetaData:
    """The tables of all models. Most indexes of the other models exist only in Postgres."""
    import_models()
    metadata = sa.MetaData()
    for table in Base.metadata.tables.values():
        table.to_metadata(metadata).indexes.clear()
    return metadata


class _Api:
    """A client of the real app, and the database behind it. ``user_id`` and ``actions`` are those of the sender."""

    def __init__(self, engine: sa.Engine):
        self.user_id = "user-1"
        self.actions: tuple[str, ...] = ALL_ACTIONS
        # Without a ``with`` block the app's lifespan, which needs a database, does not run.
        self.client = TestClient(main_app, raise_server_exceptions=False)
        self._engine = engine

    # Requests --------------------------------------------------------------------------------------------------------
    def user(self) -> AuthedUser:
        return AuthedUser(user_id=self.user_id, role="user", permissions={"project": list(self.actions)})

    async def session(self) -> AsyncIterator[AsyncSession]:
        """Replaces ``get_db_session``. What is not committed is lost."""
        engine = self._engine

        class SessionOnSqlite(Session):
            def __init__(self, **options: Any):
                super().__init__(**{**options, "bind": engine})

        async with AsyncSession(sync_session_class=SessionOnSqlite, expire_on_commit=False) as session:
            yield session

    def send(self, method: str, path: str = "", body: Any = None, *, status: int = 200, **params: Any) -> Any:
        """The body of the response, which must have this status. SQLite loses the time zone, so it is added again."""
        response = self.client.request(method, URL + path, json=body, params=params)
        assert response.status_code == status, response.text
        if not response.content:
            return None
        content = response.json()
        for item in [content, *content.get("items", [])]:
            for name in ("created_at", "updated_at"):
                if name in item:
                    time = datetime.fromisoformat(item[name])
                    item[name] = time if time.tzinfo else time.replace(tzinfo=UTC)
        return content

    def create(self, *criteria: Json, name: str = "Taxes", **other: Any) -> Json:
        body = {"name": name, "criteria": criteria or (_text("tax"),), **other}
        return self.send("POST", body=body, status=201)

    def get(self, project: Json) -> Json:
        return self.send("GET", f"/{project['id']}")

    def patch(self, project: Json, body: Json, *, status: int = 200) -> Json:
        return self.send("PATCH", f"/{project['id']}", body, status=status)

    def listed_ids(self) -> list[str]:
        return [item["id"] for item in self.send("GET")["items"]]

    # The database ----------------------------------------------------------------------------------------------------
    def _begin(self) -> AbstractContextManager[sa.Connection]:
        return self._engine.execution_options(is_test_setup=True).begin()

    def stored(self) -> list[Any]:
        """All rows of projects, only to compare them with each other."""
        with self._begin() as connection:
            return sorted(map(tuple, connection.exec_driver_sql("SELECT * FROM projects")), key=repr)

    def set_time(self, project: Json, time: datetime) -> None:
        """Make it look as if the project had been created and last changed at ``time``."""
        table = Base.metadata.tables["projects"]
        with self._begin() as connection:
            statement = sa.update(table).where(table.c.id == UUID(project["id"]))
            assert connection.execute(statement.values(created_at=time, updated_at=time)).rowcount == 1

    def add_topic(self, topic_id: int, name: str) -> None:
        values = {"is_fixed": False, "embedding": _EMBEDDING, "sentence_count": 1, "document_count": 1}
        with self._begin() as connection:
            connection.execute(sa.insert(TopicModel).values(id=topic_id, name=name, **values))

    def delete_topics(self) -> None:
        with self._begin() as connection:
            connection.execute(sa.delete(TopicModel))

    def rebuild_kb(self, *entities: tuple[int, str, str, int]) -> None:
        """Replace all entities by ``entities``, as (id, name, type, number of mentions)."""
        with self._begin() as connection:
            connection.execute(sa.delete(KBEntityModel))
            for entity_id, name, ontology_path, mention_count in entities:
                connection.execute(
                    sa.insert(KBEntityModel).values(
                        id=entity_id,
                        canonical_name=name,
                        normalized_name=name.lower(),
                        ontology_path=ontology_path,
                        embedding=_EMBEDDING,
                        mention_count=mention_count,
                    )
                )

    def add_document(self, document_id: str, title: str, *sentences: tuple[str, str]) -> None:
        with self._begin() as connection:
            connection.execute(sa.insert(DocumentModel).values(id=document_id, title=title))
            connection.execute(
                sa.insert(TextModel).values(
                    id=f"text-{document_id}", document_id=document_id, content="", embedding=_EMBEDDING
                )
            )
        self.annotate(document_id, *sentences)

    def delete_document(self, document_id: str) -> None:
        with self._begin() as connection:
            connection.execute(sa.delete(DocumentModel).where(DocumentModel.id == document_id))

    def set_title(self, document_id: str, title: str) -> None:
        with self._begin() as connection:
            connection.execute(sa.update(DocumentModel).where(DocumentModel.id == document_id).values(title=title))

    def annotate(self, document_id: str, *sentences: tuple[str, str], type_: str = "sentence") -> None:
        """Replace the annotations of a document by ``sentences``, as (id, text) in the order of the document."""
        with self._begin() as connection:
            connection.execute(sa.delete(TextAnnotationModel).where(TextAnnotationModel.document_id == document_id))
            for index, (sentence_id, content) in enumerate(sentences):
                connection.execute(
                    sa.insert(TextAnnotationModel).values(
                        id=sentence_id,
                        content=content,
                        cleaned=content,
                        normalized=content.lower(),
                        start=index * 100,
                        end=index * 100 + len(content),
                        type_=type_,
                        value=type_,
                        source="test",
                        mapping="",
                        sentence_index=index,
                        sentence_id=sentence_id,
                        is_stopword=False,
                        embedding=_EMBEDDING,
                        document_id=document_id,
                        owner_id=f"text-{document_id}",
                    )
                )


_EMBEDDING = [0.0] * config.semantic_embedding_dimension


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Api]:
    """An API without projects. The names and texts of the examples that can be saved are not unique."""
    engine = _sqlite_engine()
    _without_indexes().create_all(engine)
    event.listen(engine, "before_cursor_execute", _refuse_what_postgres_refuses)
    api = _Api(engine)
    monkeypatch.setitem(main_app.dependency_overrides, require_auth, api.user)
    monkeypatch.setitem(main_app.dependency_overrides, get_db_session, api.session)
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
    }


def test_a_project_returns_its_criteria_as_saved_with_their_names(api: _Api):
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
def test_the_limits_of_a_project_are_inclusive(api: _Api, body: Json, expected: Json):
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
def test_invalid_fields_are_refused_and_change_nothing(api: _Api, fields: Json):
    project = api.create()
    before = api.stored()

    created = api.send("POST", body={"name": "New", "criteria": [_text("tax")], **fields}, status=422)
    # The valid fields of the request must not be saved either.
    updated = api.patch(project, {"name": "New", "description": "New", **fields}, status=422)

    assert created["code"] == updated["code"] == 422
    assert api.stored() == before


@pytest.mark.parametrize("field", ["name", "criteria"])
def test_a_new_project_needs_a_name_and_criteria(api: _Api, field: str):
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
def test_a_criterion_that_cannot_be_used_is_refused_with_its_position(api: _Api, criterion: Json):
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


def test_the_list_has_the_most_recently_changed_projects_first(api: _Api):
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
def test_an_update_changes_only_the_fields_in_it(api: _Api, body: Json, changes: Json):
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


def test_an_empty_update_changes_nothing(api: _Api):
    project = api.create(_entity(1), description="What rises?")
    api.set_time(project, LONG_AGO)
    before = api.stored()

    assert api.patch(project, {}) == {**project, "created_at": LONG_AGO, "updated_at": LONG_AGO}
    assert api.stored() == before


def test_a_deleted_project_is_gone(api: _Api):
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
def test_each_change_needs_its_own_permission(api: _Api, method: str, action: str, status: int):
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
def test_a_project_of_another_user_looks_like_one_that_does_not_exist(api: _Api, method: str, body: Json | None):
    project = api.create()
    before = api.stored()

    api.user_id = "user-2"
    foreign = api.send(method, f"/{project['id']}", body, status=404)

    assert foreign == api.send(method, f"/{uuid4()}", body, status=404)
    assert foreign["code"] == 404
    listing = api.send("GET")
    assert (listing["items"], listing["total"]) == ([], 0)
    assert api.stored() == before


def test_the_sender_is_always_the_owner(api: _Api):
    claims = {"user_id": "user-2", "owner_id": "user-2", "owner": "user-2"}
    project = api.create(**claims)
    api.patch(project, {"name": "Budget", **claims})

    assert api.listed_ids() == [project["id"]]
    api.user_id = "user-2"
    assert api.listed_ids() == []


def test_every_request_needs_a_signed_in_user(api: _Api, monkeypatch: pytest.MonkeyPatch):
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
    api: _Api, entities: list[tuple[int, str, str, int]], expected: tuple[int, str, bool]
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
    api: _Api, sentences: list[tuple[str, str]], type_: str, expected_id: str | None
):
    project = api.create(_like_sentence("s-1", required=True))
    before = api.stored()

    api.annotate("doc-1", *sentences, type_=type_)

    criterion = _like_sentence(expected_id or "s-1", required=True)
    assert api.get(project)["criteria"] == [
        _shown(criterion, "Taxes rise.", missing=expected_id is None, document_id="doc-1")
    ]
    assert api.stored() == before


def test_criteria_with_equal_names_each_find_their_own_example(api: _Api):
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


def test_documents_show_their_current_title_and_topics_are_missing_until_they_return(api: _Api):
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


def test_missing_criteria_can_be_saved_again_and_are_still_found_later(api: _Api):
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


def test_criteria_can_be_saved_with_the_ids_from_before_a_rebuild(api: _Api):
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


def test_only_the_project_that_has_a_missing_criterion_can_save_it_again(api: _Api):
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


def test_saving_again_stores_the_current_name(api: _Api):
    project = api.create(_entity(1))
    api.rebuild_kb((1, "Apple Inc.", ORGANIZATION, 3))

    api.patch(project, {"criteria": api.get(project)["criteria"]})
    api.rebuild_kb((11, "Apple", ORGANIZATION, 9), (12, "Apple Inc.", ORGANIZATION, 3))

    assert api.get(project)["criteria"] == [_shown(_entity(12), "Apple Inc.")]


# ---------------------------------------------------------------------------------------------------------------------
# The migration
# ---------------------------------------------------------------------------------------------------------------------


def _migrate(connection: sa.Connection, step: str) -> None:
    """Run ``upgrade`` or ``downgrade`` of the migration on its own. The baseline needs Postgres."""
    alembic_config = Config(str(ALEMBIC_INI))
    script = ScriptDirectory.from_config(alembic_config)
    revision = script.get_revision("0015_add_projects")
    assert revision is not None
    with EnvironmentContext(alembic_config, script) as env:
        env.configure(connection=connection)
        with Operations.context(env.get_context()):
            getattr(revision.module, step)()


def _structure(connection: sa.Connection) -> Any:
    """The columns and indexes of projects. Defaults are written differently, so only their presence counts."""
    inspector = sa.inspect(connection)
    columns = {
        each["name"]: (str(each["type"]), each["nullable"], each["default"] is not None)
        for each in inspector.get_columns("projects")
    }
    primary_key = inspector.get_pk_constraint("projects")["constrained_columns"]
    return columns, primary_key, {each["name"]: each["column_names"] for each in inspector.get_indexes("projects")}


@pytest.mark.parametrize("is_new_database", [False, True])
def test_the_migration_adds_the_table_of_the_model_and_can_be_reverted(is_new_database: bool):
    """In a new database, the baseline has created the table already."""
    engine, model_engine = _sqlite_engine(), _sqlite_engine()
    import_models()
    with engine.begin() as connection, model_engine.begin() as model_connection:
        _without_indexes().tables["documents"].create(connection)
        connection.execute(sa.insert(DocumentModel).values(id="doc-1", title="Budget report"))
        if is_new_database:
            Base.metadata.tables["projects"].create(connection)

        _migrate(connection, "upgrade")
        Base.metadata.tables["projects"].create(model_connection)
        assert _structure(connection) == _structure(model_connection)

        _migrate(connection, "downgrade")
        assert sa.inspect(connection).get_table_names() == ["documents"]
        assert connection.scalar(sa.select(DocumentModel.title)) == "Budget report"
    engine.dispose()
    model_engine.dispose()
