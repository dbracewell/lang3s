"""Stand-ins for Postgres that let the real app serve projects in tests.

Postgres is replaced by an in-memory SQLite database, which has the tables of all models, and on which a real
``AsyncSession`` runs. The database refuses what would only fail with Postgres and asyncpg: NUL, integers outside int4,
and attributes that are loaded without ``await``.
"""

import json
import re
import sqlite3
from collections.abc import AsyncIterator
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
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
INT4_MAX = 2**31 - 1

_EMBEDDING = [0.0] * config.semantic_embedding_dimension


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


def refuse_what_postgres_refuses(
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


class _Cursor(sqlite3.Cursor):
    async def _async_soft_close(self) -> None:
        """An ``AsyncSession`` calls this on the cursor of every statement that selects no mapped columns."""


class _Connection(sqlite3.Connection):
    def cursor(self, factory: Any = _Cursor) -> Any:
        return super().cursor(factory)


def sqlite_engine() -> sa.Engine:
    """An empty database. Listen to ``refuse_what_postgres_refuses`` after it is set up."""
    # TestClient runs the app in another thread, which must see the same in-memory database.
    engine = sa.create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False, "factory": _Connection}
    )

    @event.listens_for(engine, "connect")
    def _configure(connection: Any, _record: Any) -> None:
        # Otherwise sqlite3 begins no transaction before an INSERT that starts with WITH, and saves it at once.
        connection.isolation_level = None
        connection.execute("PRAGMA foreign_keys=ON")
        connection.create_function("gen_random_uuid", 0, lambda: uuid4().hex)
        connection.create_function("jsonb_array_length", 1, lambda value: len(json.loads(value)))

    @event.listens_for(engine, "begin")
    def _begin(connection: sa.Connection) -> None:
        connection.exec_driver_sql("BEGIN")

    return engine


def without_indexes() -> sa.MetaData:
    """The tables of all models. Most indexes of the other models exist only in Postgres."""
    import_models()
    metadata = sa.MetaData()
    for table in Base.metadata.tables.values():
        table.to_metadata(metadata).indexes.clear()
    return metadata


class Api:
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
        response = self.client.request(method, URL + path, json=body, params=params or None)
        assert response.status_code == status, response.text
        if not response.content:
            return None
        content = response.json()
        for item in [content, *content.get("items", [])]:
            for name in ("created_at", "updated_at", "decided_at"):
                if name in item:
                    time = datetime.fromisoformat(item[name])
                    item[name] = time if time.tzinfo else time.replace(tzinfo=UTC)
        return content

    def create(self, *criteria: Json, name: str = "Taxes", **other: Any) -> Json:
        body = {"name": name, "criteria": criteria or ({"type": "text", "q": "tax"},), **other}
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


def install(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the app use the user and the database of ``api``."""
    monkeypatch.setitem(main_app.dependency_overrides, require_auth, api.user)
    monkeypatch.setitem(main_app.dependency_overrides, get_db_session, api.session)
