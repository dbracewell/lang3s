"""Story 172-documents-topic-and-kb-filters: ``GET /doc`` filtered by topic name and KB entity.

Every request goes through the real route, query model and ``TextRepository``. The Postgres session is replaced by an
in-memory SQLite database that has only the columns the listing needs, so the tests check which documents come back
and not how the SQL is written. The session also compiles each statement for Postgres and records it, for the checks
on what is sent to the real database.
"""

import re
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.pool import StaticPool

from lang3s.services.apps.main import validation_exception_handler
from lang3s.services.common.db import get_db_session
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.text.router import document_router

INT4_MAX = 2_147_483_647

SCHEMA = (
    "CREATE TABLE documents (id TEXT PRIMARY KEY, title TEXT)",
    "CREATE TABLE texts (id TEXT PRIMARY KEY, content TEXT, document_id TEXT)",
    "CREATE TABLE topics (id INTEGER PRIMARY KEY, name TEXT)",
    "CREATE TABLE sentence_topics (document_id TEXT, sentence_id TEXT, topic_id INTEGER)",
    "CREATE TABLE kb_entities (id INTEGER PRIMARY KEY, canonical_name TEXT)",
    "CREATE TABLE kb_entity_mentions (annotation_id TEXT PRIMARY KEY, document_id TEXT, kb_entity_id INTEGER)",
)


class _Session:
    """The two ``AsyncSession`` methods the listing uses, run on SQLite. ``executed`` holds (sql, bound values)."""

    def __init__(self, connection: Connection):
        self.connection = connection
        self.executed: list[tuple[str, list[Any]]] = []

    def _run(self, statement: Any) -> Any:
        compiled = statement.compile(dialect=postgresql.dialect())
        self.executed.append((str(compiled), list(compiled.params.values())))
        return self.connection.execute(statement)

    async def execute(self, statement: Any) -> Any:
        return self._run(statement)

    async def scalar(self, statement: Any) -> Any:
        return self._run(statement).scalar()


class _Corpus:
    def __init__(self, connection: Connection):
        self.connection = connection
        self.session = _Session(connection)
        app = FastAPI()
        app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
        app.include_router(document_router)
        app.dependency_overrides[require_auth] = lambda: AuthedUser(user_id="user-1", role="user", permissions={})
        app.dependency_overrides[get_db_session] = lambda: self.session
        self.client = TestClient(app, raise_server_exceptions=False)

    def _insert(self, sql: str, **values: Any) -> None:
        self.connection.execute(text(sql), values)

    def add_topic(self, topic_id: int, name: str) -> None:
        self._insert("INSERT INTO topics VALUES (:id, :name)", id=topic_id, name=name)

    def add_document(self, doc_id: str, sentences: tuple[tuple[int, ...], ...] = (), mentions: tuple[int, ...] = ()):
        """``sentences`` holds the topic ids of each sentence, ``mentions`` the KB entity id of each mention."""
        self._insert("INSERT INTO documents VALUES (:id, :id)", id=doc_id)
        self._insert("INSERT INTO texts VALUES (:id, 'content', :id)", id=doc_id)
        for index, topic_ids in enumerate(sentences):
            for topic_id in topic_ids:
                self._insert(
                    "INSERT INTO sentence_topics VALUES (:doc, :sentence, :topic)",
                    doc=doc_id,
                    sentence=f"{doc_id}-s{index}",
                    topic=topic_id,
                )
        for index, kb_id in enumerate(mentions):
            self._insert("INSERT OR IGNORE INTO kb_entities VALUES (:id, 'entity')", id=kb_id)
            self._insert(
                "INSERT INTO kb_entity_mentions VALUES (:id, :doc, :kb)", id=f"{doc_id}-m{index}", doc=doc_id, kb=kb_id
            )

    def get(self, **params: Any) -> dict[str, Any]:
        """The listing's ids, total and next cursor."""
        response = self.client.get("/doc", params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        return {
            "ids": [item["id"] for item in body["items"]],
            "total": body["total"],
            "next_cursor": body["next_cursor"],
        }


def _page(*ids: str, total: int | None = None, next_cursor: int | None = None) -> dict[str, Any]:
    return {"ids": list(ids), "total": len(ids) if total is None else total, "next_cursor": next_cursor}


@pytest.fixture
def empty_corpus() -> Iterator[_Corpus]:
    # TestClient runs the app in another thread, which must see the same in-memory database.
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    with engine.connect() as connection:
        for statement in SCHEMA:
            connection.execute(text(statement))
        yield _Corpus(connection)
    engine.dispose()


@pytest.fixture
def corpus(empty_corpus: _Corpus) -> _Corpus:
    """Two topics share the name "Climate". Documents are stored out of id order."""
    for topic_id, name in enumerate(["Climate", "Climate", "climate", "Climate change"], start=1):
        empty_corpus.add_topic(topic_id, name)
    empty_corpus.add_document("e-other-entity", sentences=((1,),), mentions=(8,))
    empty_corpus.add_document("c-similar-names", sentences=((3,), (4,)))
    # Several matches of each kind: both "Climate" topics in one sentence, another sentence, and three mentions.
    empty_corpus.add_document("a-many", sentences=((1, 2), (1,)), mentions=(7, 7, 7, 8))
    empty_corpus.add_document("f-nothing")
    empty_corpus.add_document("d-entity-only", mentions=(7,))
    empty_corpus.add_document("b-same-name", sentences=((2,),))
    return empty_corpus


ALL_IDS = ["a-many", "b-same-name", "c-similar-names", "d-entity-only", "e-other-entity", "f-nothing"]


@pytest.mark.parametrize(
    ("params", "ids"),
    [
        pytest.param({"topic": "Climate"}, ["a-many", "b-same-name", "e-other-entity"], id="topic"),
        pytest.param({"kb_id": 7}, ["a-many", "d-entity-only"], id="kb_id"),
        pytest.param({"topic": "Climate", "kb_id": 7}, ["a-many"], id="both"),
        pytest.param({"topic": "Unknown"}, [], id="unknown topic"),
        pytest.param({"kb_id": INT4_MAX}, [], id="unknown kb_id"),
        pytest.param({"topic": "Climate change", "kb_id": 7}, [], id="both exist but share no document"),
    ],
)
def test_returns_and_counts_each_matching_document_once(corpus: _Corpus, params: dict[str, Any], ids: list[str]):
    assert corpus.get(**params) == _page(*ids)


def test_without_filters_lists_every_document_in_id_order(corpus: _Corpus):
    assert corpus.get() == _page(*ALL_IDS)
    for sql, _ in corpus.session.executed:
        assert re.search(r"topics|kb_", sql) is None, sql


def test_every_page_is_filtered_and_ordered(empty_corpus: _Corpus):
    empty_corpus.add_topic(1, "Climate")
    for number in reversed(range(14)):
        matches = number % 2 == 0
        empty_corpus.add_document(f"doc-{number:02}", sentences=((1,), (1,)) if matches else ())

    first = empty_corpus.get(topic="Climate", limit=5)
    second = empty_corpus.get(topic="Climate", limit=5, cursor=2)

    assert first == _page("doc-00", "doc-02", "doc-04", "doc-06", "doc-08", total=7, next_cursor=2)
    # Only the first page counts the documents.
    assert second == _page("doc-10", "doc-12", total=0)


@pytest.mark.parametrize(
    ("name", "similar"),
    [
        ("R&D #1", "R"),
        ("a+b", "a b"),
        ("100%", "100 percent"),
        ("a_b", "axb"),
        (" Climate ", "Climate"),
        ("Énergie 日本", "Energie 日本"),
        # 255 characters, but 510 UTF-16 units and 1020 bytes.
        ("\U0001d11e" * 255, "\U0001d11e" * 254),
    ],
)
def test_topic_name_arrives_unchanged_and_matches_exactly(empty_corpus: _Corpus, name: str, similar: str):
    empty_corpus.add_topic(1, name)
    empty_corpus.add_topic(2, similar)
    empty_corpus.add_document("named", sentences=((1,),))
    empty_corpus.add_document("similar", sentences=((2,),))

    assert empty_corpus.get(topic=name) == _page("named")


@pytest.mark.parametrize(
    ("param", "value"),
    [
        ("topic", ""),
        ("topic", "x" * 256),
        ("kb_id", "0"),
        ("kb_id", "-1"),
        ("kb_id", "1.5"),
        ("kb_id", "abc"),
        ("kb_id", ""),
    ],
)
def test_invalid_filter_is_rejected_without_a_query(corpus: _Corpus, param: str, value: str):
    response = corpus.client.get("/doc", params={param: value})

    assert response.status_code == 422
    body = response.json()
    assert body["reason"] == "validation_error"
    assert f"query.{param}" in body["detail"]
    assert corpus.session.executed == []


def _storable(value: Any) -> bool:
    if isinstance(value, str):
        return "\x00" not in value
    return not isinstance(value, int) or value <= INT4_MAX


@pytest.mark.parametrize(
    "params",
    [
        {"kb_id": INT4_MAX + 1},
        {"kb_id": 10**30},
        {"topic": "Cli\x00mate"},
        {"topic": "Climate", "kb_id": INT4_MAX + 1},
        {"topic": "Cli\x00mate", "kb_id": 7},
    ],
)
def test_value_postgres_cannot_store_matches_nothing(corpus: _Corpus, params: dict[str, Any]):
    assert corpus.get(**params) == _page()
    # Postgres would answer such a value with an error, unlike SQLite.
    sent = [value for _, values in corpus.session.executed for value in values]
    assert [value for value in sent if not _storable(value)] == []
