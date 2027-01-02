"""Story 212-project-documents-api: select and reject the documents of a project.

Every request goes through the real app, routers and repositories, on the SQLite database of ``project_standins``. That
database also runs the search for matches. Functions and a translation of the SQL replace what only Postgres
has: PGroonga (which finds one word, with a fixed TF-IDF score for each sentence), the cosine distance of pgvector,
arrays, and settings that hold for one transaction.

SQLite cannot show what happens when two requests, or a request and the deletion of a document, run at the same time.
"""

import asyncio
import json
import math
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from itertools import count
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from pgvector.sqlalchemy import HALFVEC
from project_standins import (
    Api,
    Json,
    install,
    refuse_what_postgres_refuses,
    sqlite_engine,
    without_indexes,
)
from sqlalchemy import event
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.compiler import compiles

from lang3s.core import config
from lang3s.services.apps.main import app as main_app
from lang3s.services.common.base_model import Base
from lang3s.services.common.security import require_auth
from lang3s.services.common.text_models import DocumentModel
from lang3s.services.domain.kb.models import KBEntityMentionModel
from lang3s.services.domain.text.repository import TextRepository
from lang3s.services.domain.topic.models import SentenceTopicModel

LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)
ORGANIZATION = "ALL.Entity.Organization"

KEYWORD = {"type": "text", "q": "tax", "mode": "keyword"}
MEANING = {"type": "text", "q": "levy", "mode": "semantic"}
TAXES = {"type": "topic", "name": "Taxes"}
ENERGY = {"type": "topic", "name": "Energy"}


# ---------------------------------------------------------------------------------------------------------------------
# Search without Postgres
# ---------------------------------------------------------------------------------------------------------------------


@compiles(HALFVEC, "sqlite")
@compiles(ARRAY, "sqlite")
def _as_text_on_sqlite(_element: Any, _compiler: Any, **_kw: Any) -> str:
    return "TEXT"


class _JsonArray(ARRAY):
    """SQLite has no arrays, so they are sent and returned as JSON."""

    def bind_processor(self, dialect: Any) -> Any:
        return lambda value: None if value is None else json.dumps(list(value))

    def result_processor(self, dialect: Any, coltype: Any) -> Any:
        return lambda value: None if value is None else json.loads(value)


_TRANSLATIONS = (
    (r"([\w.]+) <=> (CAST\(\? AS TEXT\)|\?)", r"cosine_distance(\1, \2)"),
    (r"([\w.]+) &@~ pgroonga_condition\(", r"has_word(\1, "),
    (r"\b(scorers|index_name) => ", ""),
    (r"= ANY \((CAST\(\? AS \w+\)|\?)\)", r"IN (SELECT value FROM json_each(\1))"),
    (r"\bunnest\((CAST\(\? AS \w+\)|\?)\) AS (\w+)\((\w+)\)", r"(SELECT value AS \3 FROM json_each(\1)) AS \2"),
    (r"\bunnest\((CAST\(\? AS \w+\)|\?)\) AS (\w+)", r"(SELECT value AS \2 FROM json_each(\1)) AS \2"),
    # Without a WHERE, SQLite reads the ON after a SELECT as the condition of a join.
    (
        r"(INSERT INTO \w+ \([^)]*\)) ((?:SELECT|WITH)\b.*?) (ON CONFLICT)",
        r"\1 SELECT * FROM (\2) WHERE true \3",
    ),
)


def _vector(similarity: float) -> list[float]:
    """A unit vector with this cosine similarity to ``_vector(1)``, which is the embedding of every search text."""
    return [similarity, math.sqrt(1 - similarity**2)] + [0.0] * (config.semantic_embedding_dimension - 2)


def _cosine_distance(left: str, right: str) -> float | None:
    a, b = json.loads(left), json.loads(right)
    norm = math.hypot(*a) * math.hypot(*b)
    return 1 - math.sumprod(a, b) / norm if norm else None


def _has_word(content: str, query: str, _scorers: str, _index_name: str) -> bool:
    return re.search(rf"\b{re.escape(query.strip('"'))}\b", content, re.IGNORECASE) is not None


def _match_positions(content: str, terms: str) -> str:
    """``pgroonga_match_positions_character``: the [offset, length] of each match."""
    return json.dumps(
        [
            [match.start(), len(term)]
            for term in json.loads(terms)
            for match in re.finditer(re.escape(term), content, re.IGNORECASE)
        ]
    )


class _QueryCanceledError(Exception):
    sqlstate = "57014"


class _SearchApi(Api):
    """``Api`` with a corpus that can be searched.

    The model is unavailable if ``is_model_broken``. If ``canceled_statement`` is a number, Postgres cancels that
    statement of the next request, counted from 0 and only after the request has set a time limit.
    """

    def __init__(self) -> None:
        engine = sqlite_engine()
        metadata = without_indexes()
        # The TF-IDF score is stored as the row's address, which is what PGroonga's score function gets.
        self._annotations = metadata.tables["text_annotations"]
        self._annotations.append_column(sa.Column("tableoid", sa.Integer, server_default="0"))
        self._annotations.append_column(sa.Column("ctid", sa.Float, server_default="1"))
        metadata.create_all(engine)
        super().__init__(engine)
        self.is_model_broken = False
        self.canceled_statement: int | None = None
        self._settings: dict[str, str] = {}

        engine.dialect.colspecs = {**engine.dialect.colspecs, ARRAY: _JsonArray}
        event.listen(engine, "before_cursor_execute", self._translate, retval=True)
        event.listen(engine, "before_cursor_execute", refuse_what_postgres_refuses)
        for name in ("commit", "rollback"):
            event.listen(engine, name, lambda _connection: self._settings.clear())
        connection: Any = engine.raw_connection()
        for name, parameters, function in (
            ("set_config", 3, self._set_config),
            ("cosine_distance", 2, _cosine_distance),
            ("has_word", 4, _has_word),
            ("pgroonga_score", 2, lambda _tableoid, ctid: ctid),
            ("pgroonga_match_positions_character", 2, _match_positions),
        ):
            connection.create_function(name, parameters, function)
        connection.close()

    def close(self) -> None:
        self._engine.dispose()

    def _set_config(self, name: str, value: str, _is_local: bool) -> str:
        self._settings[name] = value
        return value

    def _translate(
        self, _connection: Any, _cursor: Any, statement: str, parameters: Any, context: Any, _executemany: bool
    ) -> tuple[str, Any]:
        is_test_setup = context is not None and context.execution_options.get("is_test_setup")
        if not is_test_setup and self.canceled_statement is not None and "statement_timeout" in self._settings:
            self.canceled_statement -= 1
            if self.canceled_statement < 0:
                self.canceled_statement = None
                raise DBAPIError(statement, parameters, _QueryCanceledError("canceling statement due to timeout"))
        for pattern, replacement in _TRANSLATIONS:
            statement = re.sub(pattern, replacement, statement, flags=re.DOTALL)
        return statement, parameters

    def embedder(self) -> Any:
        """Replaces ``Embedder``: calling it returns the loaded model."""
        if self.is_model_broken:
            raise OSError("no model")
        return lambda texts, **_: SimpleNamespace(sentence_embeddings=[_vector(1) for _ in texts])

    # The corpus ------------------------------------------------------------------------------------------------------
    def add(self, *document_ids: str) -> None:
        """Store documents that match nothing."""
        with self._begin() as connection:
            rows = [{"id": id_, "title": f"Title {id_}"} for id_ in document_ids]
            connection.execute(sa.insert(DocumentModel), rows)

    def add_match(self, document_id: str, **match: Any) -> None:
        """Store a document with one sentence, which ``annotate_match`` describes."""
        self.add_document(document_id, f"Title {document_id}")
        self.annotate_match(document_id, f"s-{document_id}", **match)

    def annotate_match(
        self,
        document_id: str,
        sentence_id: str,
        text: str = "Other.",
        *,
        tf_idf: float = 1,
        similarity: float = 0,
        topic_id: int | None = None,
        entity_id: int | None = None,
    ) -> None:
        """Replace the annotations of a document by one sentence, which is also the mention of the entity."""
        self.annotate(document_id, (sentence_id, text))
        ids = {"document_id": document_id}
        with self._begin() as connection:
            values = {"embedding": _vector(similarity), "ctid": tf_idf}
            table = self._annotations
            connection.execute(sa.update(table).where(table.c.id == sentence_id).values(values))
            if topic_id is not None:
                row = {**ids, "sentence_id": sentence_id, "topic_id": topic_id, "similarity": 0.9}
                connection.execute(sa.insert(SentenceTopicModel).values(row))
            if entity_id is not None:
                row = {**ids, "annotation_id": sentence_id, "kb_entity_id": entity_id, "confidence": 1.0}
                connection.execute(sa.insert(KBEntityMentionModel).values(row))

    def count_documents(self) -> int | None:
        with self._begin() as connection:
            return connection.scalar(sa.select(sa.func.count()).select_from(DocumentModel))

    async def delete_all_documents(self) -> None:
        async for session in self.session():
            await TextRepository(session).delete_all_documents()

    # Decisions -------------------------------------------------------------------------------------------------------
    def decide(self, project: Json, state: str, *document_ids: str) -> int:
        """Set the state of documents, and return how many changed."""
        body = {"document_ids": document_ids, "state": state}
        response = self.send("PUT", f"/{project['id']}/documents", body)
        assert response == {"changed": response["changed"]}
        return response["changed"]

    def decide_all(self, project: Json, state: str) -> int:
        """Set the state of all open matches, and return how many changed."""
        response = self.send("PUT", f"/{project['id']}/matches", {"state": state})
        assert response == {"changed": response["changed"]}
        return response["changed"]

    def set_decided_at(self, project: Json, time: datetime, *document_ids: str) -> None:
        """Make it look as if the documents had been decided at ``time``."""
        table = Base.metadata.tables["project_documents"]
        is_decided = (table.c.project_id == UUID(project["id"]), table.c.document_id.in_(document_ids))
        with self._begin() as connection:
            result = connection.execute(sa.update(table).where(*is_decided).values(decided_at=time))
            assert result.rowcount == len(document_ids)

    def stored(self) -> list[Any]:
        """All rows of projects and decisions, only to compare them with each other."""
        with self._begin() as connection:
            decisions = sorted(map(tuple, connection.exec_driver_sql("SELECT * FROM project_documents")))
        return super().stored() + decisions

    def documents(self, project: Json, state: str, **paging: int) -> Json:
        return self.send("GET", f"/{project['id']}/documents", state=state, **paging)

    def decided(self, project: Json) -> dict[str, list[str]]:
        """The ids of the selected and rejected documents, up to 200 each, in order.

        Those decided at ``LONG_AGO`` have a *.
        """
        return {
            state: [
                item["id"] + "*" * (item["decided_at"] == LONG_AGO)
                for cursor in (1, 2)
                for item in self.documents(project, state, cursor=cursor, limit=100)["items"]
            ]
            for state in ("selected", "rejected")
        }

    def matches(self, project: Json, **paging: int) -> Json:
        return self.send("GET", f"/{project['id']}/matches", **paging)

    def match_ids(self, project: Json) -> list[str]:
        return _ids(self.matches(project, limit=100))

    def search(self, *criteria: Json, **paging: int) -> Json:
        response = self.client.post("/search/documents", json={"criteria": criteria, **paging})
        assert response.status_code == 200, response.text
        return response.json()


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Iterator[_SearchApi]:
    """An API without projects and documents. The topics "Taxes" (1) and "Energy" (2) exist."""
    api = _SearchApi()
    install(api, monkeypatch)
    monkeypatch.setattr("lang3s.nlp.embedding.Embedder", api.embedder)
    monkeypatch.setattr(config, "search_min_similarity", 0.5)
    api.add_topic(1, "Taxes")
    api.add_topic(2, "Energy")
    yield api
    api.close()


def _ids(body: Json) -> list[str]:
    return [item["id"] for item in body["items"]]


def _counts(project: Json) -> tuple[int, int]:
    return project["selected_count"], project["rejected_count"]


def _paging(body: Json) -> tuple[int, int, int | None, int | None]:
    return body["total"], body["total_pages"], body["previous_cursor"], body["next_cursor"]


# ---------------------------------------------------------------------------------------------------------------------
# Deciding on single documents
# ---------------------------------------------------------------------------------------------------------------------


def test_documents_move_between_the_states(api: _SearchApi):
    """None of them matches the criteria."""
    api.add("d1", "d2", "d3", "d4", "d5")
    project = api.create(TAXES)

    # An id that is sent twice counts once.
    assert api.decide(project, "selected", "d2", "d1", "d2") == 2
    api.set_decided_at(project, LONG_AGO, "d1", "d2")

    assert api.decide(project, "selected", "d1", "d3") == 1
    assert api.decided(project) == {"selected": ["d3", "d1*", "d2*"], "rejected": []}

    assert api.decide(project, "rejected", "d1", "d4") == 2
    assert api.decided(project) == {"selected": ["d3", "d2*"], "rejected": ["d1", "d4"]}

    # d5 is undecided already.
    assert api.decide(project, "undecided", "d2", "d5", "d1", "d2") == 2
    assert api.decided(project) == {"selected": ["d3"], "rejected": ["d4"]}


def test_a_thousand_documents_can_be_set_at_once(api: _SearchApi):
    ids = [f"d{number:03}" for number in range(1000)]
    api.add(*ids)
    project = api.create(TAXES)

    assert api.decide(project, "selected", *ids) == 1000
    assert _counts(api.get(project)) == (1000, 0)


@pytest.mark.parametrize(
    ("method", "path", "body", "params"),
    [
        pytest.param("PUT", "documents", {"document_ids": [], "state": "selected"}, {}, id="no documents"),
        pytest.param("PUT", "documents", {"document_ids": ["d1"] * 1001, "state": "selected"}, {}, id="1001 documents"),
        pytest.param("PUT", "documents", {"document_ids": ["d1"], "state": "open"}, {}, id="unknown state"),
        pytest.param("PUT", "documents", {"document_ids": ["d1"]}, {}, id="no state"),
        pytest.param("PUT", "matches", {"state": "undecided"}, {}, id="matches to undecided"),
        pytest.param("GET", "documents", None, {"state": "undecided"}, id="list of undecided"),
        pytest.param("GET", "documents", None, {}, id="list without state"),
    ],
)
def test_invalid_requests_are_refused(api: _SearchApi, method: str, path: str, body: Json | None, params: Json):
    api.add_match("d1", topic_id=1)
    project = api.create(TAXES)

    assert api.send(method, f"/{project['id']}/{path}", body, status=422, **params)["code"] == 422
    assert _counts(api.get(project)) == (0, 0)


@pytest.mark.parametrize("unknown", ["d9", "d1\x00"])
@pytest.mark.parametrize("state", ["selected", "rejected", "undecided"])
def test_one_unknown_document_means_that_nothing_changes(api: _SearchApi, state: str, unknown: str):
    api.add("d1", "d2", "d3")
    project = api.create(TAXES)
    api.decide(project, "selected", "d1")
    api.decide(project, "rejected", "d2")
    before = api.stored()

    body = {"document_ids": ["d1", "d2", "d3", unknown], "state": state}
    error = api.send("PUT", f"/{project['id']}/documents", body, status=404)

    assert error["code"] == 404
    assert api.stored() == before


def test_a_project_moves_to_the_top_of_the_list_only_if_a_decision_changes(api: _SearchApi):
    api.add_match("match", topic_id=1)
    api.add("d1", "d2")
    project, other = api.create(TAXES), api.create(TAXES)
    api.decide(project, "selected", "d1")

    def reset() -> list[Any]:
        api.set_time(project, LONG_AGO)
        api.set_time(other, LONG_AGO + timedelta(days=1))
        return api.stored()

    for state, document_id in (("rejected", "d2"), ("rejected", "d1"), ("undecided", "d1")):
        reset()
        assert api.decide(project, state, document_id) == 1
        assert api.get(project)["updated_at"] > LONG_AGO + timedelta(days=1)
        assert api.listed_ids() == [project["id"], other["id"]]
        # The same request again changes nothing.
        before = reset()
        assert api.decide(project, state, document_id) == 0
        assert api.stored() == before


# ---------------------------------------------------------------------------------------------------------------------
# Reading the decisions
# ---------------------------------------------------------------------------------------------------------------------


def test_decided_documents_are_listed_with_the_most_recently_decided_first(api: _SearchApi):
    """Groups of four were decided at the same time, so a group is on two pages of five."""
    ids = [f"d{number:02}" for number in range(12)]
    api.add(*ids, "rejected", "other")
    project, other = api.create(TAXES), api.create(TAXES)
    api.decide(project, "selected", *ids)
    api.decide(project, "rejected", "rejected")
    api.decide(other, "selected", "other")
    times = {id_: LONG_AGO + timedelta(days=index * 5 % 12 // 4) for index, id_ in enumerate(ids)}
    for id_, time in times.items():
        api.set_decided_at(project, time, id_)
    api.set_title("d00", "New title")

    # Reading needs no permission.
    api.actions = ()
    pages = [api.documents(project, "selected", cursor=cursor, limit=5) for cursor in (1, 2, 3, 4)]

    expected = [
        {"id": id_, "title": "New title" if id_ == "d00" else f"Title {id_}", "decided_at": times[id_]}
        for id_ in sorted(ids, key=times.__getitem__, reverse=True)
    ]
    assert [page["items"] for page in pages] == [expected[:5], expected[5:10], expected[10:], []]
    assert [_paging(page) for page in pages] == [(12, 3, None, 2), (12, 3, 1, 3), (12, 3, 2, None), (12, 3, 3, None)]
    rejected = api.documents(project, "rejected")
    assert (_ids(rejected), _paging(rejected)) == (["rejected"], (1, 1, None, None))


def test_each_project_has_its_own_decisions_and_their_numbers(api: _SearchApi):
    api.add("d1", "d2", "d3")
    first, second, empty = (api.create(TAXES, name=name) for name in ("first", "second", "empty"))
    api.decide(first, "selected", "d1", "d2")
    api.decide(first, "rejected", "d3")
    api.decide(second, "rejected", "d1", "d2")

    assert {item["name"]: _counts(item) for item in api.send("GET")["items"]} == {
        "first": (2, 1),
        "second": (0, 2),
        "empty": (0, 0),
    }
    assert [_counts(api.get(project)) for project in (first, second, empty)] == [(2, 1), (0, 2), (0, 0)]
    assert _counts(api.patch(first, {"description": "New"})) == (2, 1)

    assert api.decide(second, "undecided", "d1", "d2", "d3") == 2
    assert api.decided(first) == {"selected": ["d1", "d2"], "rejected": ["d3"]}
    assert api.decided(second) == {"selected": [], "rejected": []}


# ---------------------------------------------------------------------------------------------------------------------
# Open matches
# ---------------------------------------------------------------------------------------------------------------------


def test_open_matches_are_the_results_of_the_search_without_the_decided_documents(api: _SearchApi):
    for number in range(20):
        api.add_match(
            f"d{number:02}",
            text="A tax." if number % 3 else "Other.",
            tf_idf=number * 7 % 20,
            similarity=0.9 - number / 100 if number % 2 else 0,
            topic_id=1 if number < 14 else None,
        )
    criteria = (KEYWORD, {**TAXES, "required": True}, MEANING)
    found = api.search(*criteria, limit=100)
    assert found["total"] == 14
    assert {tuple(item["matched"]) for item in found["items"]} == {(1,), (0, 1), (1, 2), (0, 1, 2)}
    project, other = api.create(*criteria), api.create(*criteria)

    # Reading needs no permission.
    actions, api.actions = api.actions, ()
    assert api.matches(project, limit=100) == found
    api.actions = actions

    ids = _ids(found)
    api.decide(project, "selected", ids[0], ids[6])
    api.decide(project, "rejected", ids[7])
    api.decide(other, "selected", ids[1])
    pages = [api.matches(project, cursor=cursor, limit=5) for cursor in (1, 2, 3, 4)]

    remaining = [item for item in found["items"] if item["id"] not in (ids[0], ids[6], ids[7])]
    assert [page["items"] for page in pages] == [remaining[:5], remaining[5:10], remaining[10:], []]
    assert [_paging(page) for page in pages] == [(11, 3, None, 2), (11, 3, 1, 3), (11, 3, 2, None), (11, 3, 3, None)]

    api.decide(project, "undecided", ids[0])
    assert api.match_ids(project) == [ids[0], *(item["id"] for item in remaining)]
    # The search itself has no project.
    assert api.search(*criteria, limit=100) == found


@pytest.mark.parametrize("state", ["selected", "rejected"])
def test_all_open_matches_can_be_decided_at_once(api: _SearchApi, state: str):
    ids = [f"d{number:03}" for number in range(120)]
    for id_ in ids:
        api.add_match(id_, topic_id=1)
    api.add("no-match")
    project, other = api.create(TAXES), api.create(TAXES)
    api.decide(project, "selected", "d000")
    api.decide(project, "rejected", "d001", "no-match")
    api.set_decided_at(project, LONG_AGO, "d000", "d001", "no-match")
    api.set_time(project, LONG_AGO)

    assert api.decide_all(project, state) == 118

    decided = api.decided(project)
    kept = {"selected": ["d000*"], "rejected": ["d001*", "no-match*"]}
    assert decided == kept | {state: ids[2:] + kept[state]}
    assert api.get(project)["updated_at"] > LONG_AGO
    assert api.matches(project)["total"] == 0
    assert api.matches(other)["total"] == 120

    # Nothing is open any more, so nothing changes.
    api.set_time(project, LONG_AGO)
    before = api.stored()
    assert api.decide_all(project, "rejected" if state == "selected" else "selected") == 0
    assert api.stored() == before

    # A document that arrives later is an open match.
    api.add_match("new", topic_id=1)
    assert api.match_ids(project) == ["new"]


def test_decided_documents_do_not_make_room_for_ones_that_are_less_similar(api: _SearchApi):
    """A search by meaning finds the closest 200 documents, decided or not."""
    for number in range(203):
        api.add_match(f"d{number:03}", similarity=0.99 - number / 500)
    project = api.create(MEANING)
    api.decide(project, "selected", "d000", "d001")

    assert api.matches(project)["total"] == 198
    assert api.decide_all(project, "rejected") == 198
    assert api.matches(project)["total"] == 0
    assert api.decide_all(project, "rejected") == 0


def test_criteria_match_by_their_current_ids_and_decisions_are_kept(api: _SearchApi):
    example = {"type": "similar_sentence", "sentence_id": "s-example"}

    def annotate(prefix: str, entity_id: int) -> None:
        api.rebuild_kb((entity_id, "Apple", ORGANIZATION, 1))
        api.annotate_match("example", f"{prefix}-example", "Taxes rise.", similarity=1)
        api.annotate_match("both", f"{prefix}-both", similarity=0.9, entity_id=entity_id)
        api.annotate_match("entity", f"{prefix}-entity", entity_id=entity_id)
        api.annotate_match("similar", f"{prefix}-similar", similarity=0.8)
        api.annotate_match("selected", f"{prefix}-selected", entity_id=entity_id)
        api.annotate_match("rejected", f"{prefix}-rejected", entity_id=entity_id)

    for document_id in ("example", "both", "entity", "similar", "selected", "rejected"):
        api.add_document(document_id, document_id)
    annotate("s", 1)
    project = api.create({"type": "kb_entity", "kb_entity_id": 1, "required": True}, example)
    api.decide(project, "selected", "selected")
    api.decide(project, "rejected", "rejected")
    api.set_decided_at(project, LONG_AGO, "selected", "rejected")

    annotate("n", 11)

    body = api.matches(project)
    assert {item["id"]: item["matched"] for item in body["items"]} == {"both": [0, 1], "entity": [0]}
    assert body["missing"] == []
    assert api.decided(project) == {"selected": ["selected*"], "rejected": ["rejected*"]}
    assert api.decide_all(project, "selected") == 2
    assert api.decided(project) == {"selected": ["both", "entity", "selected*"], "rejected": ["rejected*"]}

    # Decided documents need not match the new criteria.
    assert _counts(api.patch(project, {"criteria": [TAXES]})) == (3, 1)
    assert api.decided(project) == {"selected": ["both", "entity", "selected*"], "rejected": ["rejected*"]}


@pytest.mark.parametrize(
    ("criteria", "missing", "expected"),
    [
        pytest.param([TAXES, {**ENERGY, "required": True}], [1], [], id="required"),
        pytest.param([ENERGY], [0], [], id="all"),
        pytest.param([ENERGY, TAXES], [0], ["d1"], id="optional"),
    ],
)
def test_a_missing_criterion_is_named(api: _SearchApi, criteria: list[Json], missing: list[int], expected: list[str]):
    api.add_match("d1", topic_id=1)
    project = api.create(*criteria)
    api.delete_topics()
    api.add_topic(3, "Taxes")
    api.annotate_match("d1", "s-new", topic_id=3)
    api.set_time(project, LONG_AGO)

    body = api.matches(project)

    assert (_ids(body), body["total"], body["missing"]) == (expected, len(expected), missing)
    assert api.decide_all(project, "selected") == len(expected)
    assert api.decided(project)["selected"] == expected
    assert (api.get(project)["updated_at"] > LONG_AGO) == bool(expected)


@pytest.mark.parametrize(("method", "body"), [("GET", None), ("PUT", {"state": "selected"})])
def test_nothing_changes_if_the_search_is_unavailable_or_takes_too_long(
    api: _SearchApi, method: str, body: Json | None
):
    api.add_match("d1", text="A tax.", topic_id=1)
    api.add_match("d2", similarity=0.9, topic_id=1)
    project = api.create(KEYWORD, MEANING, TAXES)
    path = f"/{project['id']}/matches"
    api.set_time(project, LONG_AGO)

    api.is_model_broken = True
    assert api.send(method, path, body, status=503)["code"] == 503
    assert _counts(api.get(project)) == (0, 0)
    assert api.get(project)["updated_at"] == LONG_AGO

    # Whichever of the statements takes too long.
    api.is_model_broken = False
    for number in count():
        api.canceled_statement = number
        before = api.stored()
        response = api.client.request(method, f"/projects{path}", json=body)
        if api.canceled_statement is not None:
            break
        assert (response.status_code, response.json()["code"]) == (503, 503), f"statement {number}: {response.text}"
        assert api.stored() == before
    assert number > 0
    assert response.status_code == 200
    api.canceled_statement = None
    assert api.matches(project)["total"] == (2 if method == "GET" else 0)


# ---------------------------------------------------------------------------------------------------------------------
# Deleting
# ---------------------------------------------------------------------------------------------------------------------


def test_deleted_documents_leave_all_projects_and_deleted_projects_leave_the_documents(api: _SearchApi):
    api.add("d1", "d2", "d3")
    first, second, deleted = api.create(TAXES), api.create(TAXES), api.create(TAXES)
    for project in (first, second, deleted):
        api.decide(project, "selected", "d1", "d2")
        api.decide(project, "rejected", "d3")

    api.send("DELETE", f"/{deleted['id']}", status=204)
    assert api.count_documents() == 3
    assert [_counts(api.get(project)) for project in (first, second)] == [(2, 1), (2, 1)]

    api.delete_document("d1")
    for project in (first, second):
        assert api.decided(project) == {"selected": ["d2"], "rejected": ["d3"]}
        assert _counts(api.get(project)) == (1, 1)

    asyncio.run(api.delete_all_documents())
    assert sorted(api.listed_ids()) == sorted([first["id"], second["id"]])
    assert [_counts(api.get(project)) for project in (first, second)] == [(0, 0), (0, 0)]


# ---------------------------------------------------------------------------------------------------------------------
# Permissions and ownership
# ---------------------------------------------------------------------------------------------------------------------

_REQUESTS: list[tuple[str, str, Json | None]] = [
    ("GET", "documents?state=selected", None),
    ("PUT", "documents", {"document_ids": ["d1"], "state": "selected"}),
    ("PUT", "documents", {"document_ids": ["d1", "d9"], "state": "selected"}),
    ("GET", "matches", None),
    ("PUT", "matches", {"state": "selected"}),
]


@pytest.mark.parametrize(("method", "path", "body"), _REQUESTS)
def test_a_project_of_another_user_looks_like_one_that_does_not_exist(
    api: _SearchApi, method: str, path: str, body: Json | None
):
    """Also if something else is wrong: a document is unknown, or the search of the project is unavailable."""
    api.add_match("d1", similarity=0.9)
    project = api.create(MEANING)
    api.is_model_broken = True
    api.user_id = "user-2"

    foreign = api.send(method, f"/{project['id']}/{path}", body, status=404)

    assert foreign == api.send(method, f"/{uuid4()}/{path}", body, status=404)
    # Not the error for a path that does not exist.
    assert foreign["code"] == 404
    api.user_id = "user-1"
    assert _counts(api.get(project)) == (0, 0)


@pytest.mark.parametrize(("method", "path", "body"), [each for each in _REQUESTS if each[0] == "PUT"])
def test_every_change_needs_the_permission_to_update(api: _SearchApi, method: str, path: str, body: Json):
    """Without it, the response does not tell whether the project and the documents exist."""
    api.add_match("d1", topic_id=1)
    project = api.create(TAXES)
    api.actions = ("create", "delete", "share")

    refusals = [api.send(method, f"/{id_}/{path}", body, status=403) for id_ in (project["id"], uuid4())]

    assert refusals[0] == refusals[1]
    assert refusals[0]["code"] == 403
    assert _counts(api.get(project)) == (0, 0)


@pytest.mark.parametrize(("method", "path", "body"), _REQUESTS)
def test_every_request_needs_a_signed_in_user(
    api: _SearchApi, monkeypatch: pytest.MonkeyPatch, method: str, path: str, body: Json | None
):
    project = api.create(TAXES)
    monkeypatch.delitem(main_app.dependency_overrides, require_auth)

    api.send(method, f"/{project['id']}/{path}", body, status=401)
