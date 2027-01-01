"""Stories 206-document-search-api and 221-common-words-in-sentence-search: ``POST /search/documents`` and the SQL
behind it.

PGroonga and pgvector indexes exist only in Postgres. The tests therefore

* run ``fuse_documents`` on SQLite with fixed hits,
* send requests to the real app, whose real repository runs on DuckDB. DuckDB understands SQL compiled for Postgres, has
  the ``<=>`` operator, and sorts NaN above every number as Postgres does. PGroonga is replaced by functions that
  understand the query syntax of ``parse_query``, and by a fixed TF-IDF score for each sentence,
* check the settings, which only Postgres has, on the statements sent.
"""

import json
import math
import re
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import duckdb
import pyarrow as pa
import pytest
from fastapi.testclient import TestClient
from pgvector import HalfVector
from sqlalchemy import Column, Float, MetaData, String, Table, create_engine, insert, select
from sqlalchemy.dialects.postgresql import asyncpg
from sqlalchemy.engine.result import IteratorResult, SimpleResultMetaData
from sqlalchemy.exc import DBAPIError

from lang3s.core import config
from lang3s.services.apps.main import app as main_app
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.search.documents import DocumentSearchRepository, fuse_documents
from lang3s.services.domain.search.query import SearchQueryError, parse_query
from lang3s.services.domain.search.router import get_document_search_repository

type Hits = list[tuple[str, float]]
type Criterion = dict[str, Any]

URL = "/search/documents"


# ---------------------------------------------------------------------------------------------------------------------
# Fusion of the criteria
# ---------------------------------------------------------------------------------------------------------------------


def _fuse(criteria: list[Hits], required: list[bool]) -> list[tuple[str, float, int]]:
    """Run ``fuse_documents`` on SQLite and return its rows, best first."""
    metadata = MetaData()
    tables = [
        Table(f"hits_{position}", metadata, Column("document_id", String), Column("score", Float))
        for position in range(len(criteria))
    ]
    engine = create_engine("sqlite://")
    with engine.connect() as connection:
        metadata.create_all(connection)
        for table, hits in zip(tables, criteria, strict=True):
            for document_id, score in hits:
                connection.execute(insert(table).values(document_id=document_id, score=score))
        # Like the searches by similarity, each input has its own order and limit.
        selects = [
            select(table.c.document_id, table.c.score).order_by(table.c.score.desc()).limit(200) for table in tables
        ]
        fused = fuse_documents(selects, required).subquery()
        rows = connection.execute(
            select(fused.c.id, fused.c.score, fused.c.matched).order_by(fused.c.score.desc(), fused.c.id)
        ).all()
    engine.dispose()
    return [(row.id, row.score, row.matched) for row in rows]


@pytest.mark.parametrize(
    ("criteria", "required", "expected"),
    [
        pytest.param(
            [[("b", 2.0), ("a", 7.5), ("c", 1.0)]],
            [False],
            [("a", [1]), ("b", [2]), ("c", [3])],
            id="ranked by score",
        ),
        pytest.param(
            # A tie takes up as many ranks as it has documents.
            [[("c", 5.0), ("b", 3.0), ("a", 3.0), ("d", 1.0)]],
            [False],
            [("c", [1]), ("a", [2]), ("b", [2]), ("d", [4])],
            id="equal scores share a rank and are ordered by id",
        ),
        pytest.param(
            [[("a", 2.0), ("b", 2.0), ("c", 2.0)], [("c", 0.5)]],
            [False, False],
            [("c", [1, 1]), ("a", [1, None]), ("b", [1, None])],
            id="a second criterion breaks a tie",
        ),
        pytest.param(
            [[("a", 9.0), ("b", 8.0)], [("c", 0.9)], [("b", 3.0), ("d", 2.0)]],
            [False, False, False],
            [("b", [2, None, 1]), ("a", [1, None, None]), ("c", [None, 1, None]), ("d", [None, None, 2])],
            id="any criterion is enough",
        ),
        pytest.param(
            [[("a", 9.0), ("b", 8.0), ("c", 7.0)], [("d", 0.9), ("c", 0.8)], [("c", 2.0), ("b", 1.0), ("d", 1.0)]],
            [False, False, True],
            # The ranks are those among all hits of a criterion.
            [("c", [3, 2, 1]), ("d", [None, 1, 2]), ("b", [2, None, 2])],
            id="one required criterion",
        ),
        pytest.param(
            [[("a", 9.0), ("b", 8.0), ("c", 7.0)], [("d", 0.9), ("c", 0.8)], [("c", 2.0), ("b", 1.0), ("d", 1.0)]],
            [True, False, True],
            [("c", [3, 2, 1]), ("b", [2, None, 2])],
            id="several required criteria",
        ),
        pytest.param([[("a", 1.0)], []], [False, True], [], id="required criterion without hits"),
        pytest.param([[("a", 1.0)], []], [True, False], [("a", [1, None])], id="other criterion without hits"),
        pytest.param([[], []], [False, False], [], id="no hits"),
        pytest.param(
            [[]] * 19 + [[("a", 1.0)]], [False] * 19 + [True], [("a", [None] * 19 + [1])], id="twenty criteria"
        ),
    ],
)
def test_fusion_returns_each_document_once_with_its_score_and_criteria(
    criteria: list[Hits], required: list[bool], expected: list[tuple[str, list[int | None]]]
):
    """``expected`` has the rank of each document in each criterion."""
    rows = _fuse(criteria, required)

    assert [id_ for id_, _, _ in rows] == [id_ for id_, _ in expected]
    for (_, score, matched), (_, ranks) in zip(rows, expected, strict=True):
        assert score == pytest.approx(sum(1 / (60 + rank) for rank in ranks if rank))
        assert matched == sum(1 << position for position, rank in enumerate(ranks) if rank)


def test_the_same_ranks_in_other_criteria_give_exactly_the_same_score():
    """Floats can differ in the last digit if they are added in another order. The id would then not decide."""

    def hits(second: str, seventh: str) -> Hits:
        return [(id_, -rank) for rank, id_ in enumerate(["p", second, "q", "r", "s", "t", seventh])]

    rows = _fuse([[("a", 1.0), ("b", 1.0)], hits("b", "a"), hits("a", "b")], [True, False, False])

    assert [id_ for id_, _, _ in rows] == ["a", "b"]
    assert rows[0][1] == rows[1][1]


# ---------------------------------------------------------------------------------------------------------------------
# A database without Postgres
# ---------------------------------------------------------------------------------------------------------------------


def _vector(similarity: float) -> list[float]:
    """A unit vector with this cosine similarity to ``_vector(1)``, which is the embedding of every search text."""
    return [similarity, math.sqrt(1 - similarity**2)]


def _contains(content: str, query: str) -> bool:
    """PGroonga's ``&@~`` for the queries of ``parse_query``. A term matches whole words in any case."""
    tokens = re.findall(r'"(?:[^"\\]|\\.)*"|[()-]|[^\s()"]+', query)

    def any_of() -> bool:
        found = all_of()
        while tokens and tokens[0] == "OR":
            tokens.pop(0)
            found = all_of() or found
        return found

    def all_of() -> bool:
        found = True
        while tokens and tokens[0] not in (")", "OR"):
            is_negated = tokens[0] == "-"
            if is_negated:
                tokens.pop(0)
            found = (operand() != is_negated) and found
        return found

    def operand() -> bool:
        token = tokens.pop(0)
        if token == "(":
            found = any_of()
            assert tokens.pop(0) == ")", query
            return found
        term = re.sub(r"\\(.)", r"\1", token[1:-1]) if token.startswith('"') else token
        return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", content, re.IGNORECASE) is not None

    found = any_of()
    assert not tokens, query
    return found


def _match_positions(content: str, terms: list[str]) -> list[list[int]]:
    """``pgroonga_match_positions_character``: the [offset, length] of each match. It finds no term with whitespace."""
    words = [term for term in terms if not re.search(r"\s", term)]
    matches = (match for word in words for match in re.finditer(re.escape(word), content, re.IGNORECASE))
    return sorted([match.start(), len(match.group())] for match in matches)


def _replace_keyword_operator(sql: str) -> str:
    """Turn ``content &@~ condition(...)`` into a function call, because DuckDB does not have the operator."""
    while match := re.search(r"([\w.]+) &@~? ", sql):
        end = match.end()
        depth = 0
        while end < len(sql) and (depth or not re.match(r"[\s),]", sql[end])):
            depth += (sql[end] == "(") - (sql[end] == ")")
            end += 1
        sql = f"{sql[: match.start()]}contains_terms({match[1]}, {sql[match.end() : end]}){sql[end:]}"
    return sql


_TABLES = {
    "documents": "id VARCHAR, title VARCHAR, metadata JSON",
    "texts": "id VARCHAR, document_id VARCHAR, content VARCHAR, embedding FLOAT[2]",
    # The fixed TF-IDF score is stored as the row's address, which is what PGroonga's score function gets.
    "text_annotations": (
        "id VARCHAR, document_id VARCHAR, owner_id VARCHAR, sentence_id VARCHAR, sentence_index INTEGER, type VARCHAR, "
        "content VARCHAR, is_stopword BOOLEAN, embedding FLOAT[2], tableoid INTEGER, ctid DOUBLE"
    ),
    "topics": "id INTEGER, name VARCHAR",
    "sentence_topics": "document_id VARCHAR, sentence_id VARCHAR, topic_id INTEGER, similarity DOUBLE",
    "kb_entities": "id INTEGER, canonical_name VARCHAR",
    "kb_entity_mentions": "annotation_id VARCHAR, document_id VARCHAR, kb_entity_id INTEGER, confidence DOUBLE",
}


class _Session:
    """The ``AsyncSession`` query methods, run on DuckDB.

    ``log`` holds the settings, as (name, value, transaction only), and the SQL of the other statements, in order.
    ``values`` holds all bound values. ``failure`` is an error to raise, and a part of the SQL that raises it.
    """

    def __init__(self, connection: duckdb.DuckDBPyConnection):
        self.connection = connection
        self.log: list[tuple[str, str, bool] | str] = []
        self.values: list[Any] = []
        self.failure: tuple[DBAPIError, str] | None = None
        for name, function, parameters, result in (
            ("set_config", self._set_config, ["VARCHAR", "VARCHAR", "BOOLEAN"], "VARCHAR"),
            ("contains_terms", _contains, ["VARCHAR", "VARCHAR"], "BOOLEAN"),
            ("pgroonga_match_positions_character", _match_positions, ["VARCHAR", "VARCHAR[]"], "INTEGER[][]"),
        ):
            connection.create_function(name, function, parameters, result)  # type: ignore[arg-type]
        connection.execute("CREATE MACRO pgroonga_condition(q, scorers := NULL, index_name := NULL) AS q")
        connection.execute("CREATE MACRO pgroonga_score(tableoid, ctid) AS ctid")

    def _set_config(self, name: str, value: str, is_local: bool) -> str:
        self.log.append((name, value, is_local))
        return value

    def _run(self, statement: Any) -> Any:
        compiled = statement.compile(dialect=asyncpg.dialect(), compile_kwargs={"render_postcompile": True})
        sql = str(compiled)
        values = [compiled.params[name] for name in compiled.positiontup or []]
        values = [value.to_list() if isinstance(value, HalfVector) else value for value in values]
        values = [list(value) if isinstance(value, tuple) else value for value in values]
        # Postgres refuses NUL. DuckDB itself refuses integers that are too large for their type.
        assert "\x00" not in "".join(map(str, values)), sql
        if "set_config" not in sql:
            self.log.append(sql)
            self.values += values
            if self.failure is not None and self.failure[1] in sql:
                raise self.failure[0]
        # In DuckDB, FLOAT has only half the precision.
        sql = re.sub(r"\bFLOAT\b", "DOUBLE", sql)
        sql = re.sub(r"HALFVEC\(\d+\)", "FLOAT[2]", sql).replace("JSONB", "JSON")
        cursor = self.connection.execute(_replace_keyword_operator(sql), values)
        columns = cursor.description or []
        is_vector = [str(column[1]) == "FLOAT[2]" for column in columns]
        rows = [
            tuple(HalfVector(list(value)) if vector and value else value for value, vector in zip(row, is_vector))
            for row in cursor.fetchall()
        ]
        return IteratorResult(SimpleResultMetaData([column[0] for column in columns]), iter(rows))

    async def execute(self, statement: Any) -> Any:
        return self._run(statement)

    async def scalar(self, statement: Any) -> Any:
        return self._run(statement).scalar()

    async def scalars(self, statement: Any) -> Any:
        return self._run(statement).scalars()


class _FakeModel:
    """Replaces ``Embedder``: calling it returns the loaded model."""

    def __init__(self) -> None:
        self.broken = False
        self.texts: list[str] = []

    def __call__(self) -> Any:
        if self.broken:
            raise OSError("/srv/models/embedding has no nli_compressed.pt")
        return self._embed

    def _embed(self, texts: list[str], **_: Any) -> SimpleNamespace:
        self.texts += texts
        return SimpleNamespace(sentence_embeddings=[_vector(1) for _ in texts])


class _Corpus:
    """The stored documents, and a client of the real app that searches them."""

    def __init__(self, connection: duckdb.DuckDBPyConnection, client: TestClient, model: _FakeModel):
        self.session = _Session(connection)
        self.client = client
        self.model = model
        self._rows: dict[str, list[dict[str, Any]]] = {name: [] for name in _TABLES}
        self._documents: set[str] = set()

    def document(self, document_id: str, *, embedding: list[float] | None = None, language: str | None = "en") -> None:
        self._documents.add(document_id)
        metadata = json.dumps({"language": language} if language else {})
        self._rows["documents"].append({"id": document_id, "title": f"Title {document_id}", "metadata": metadata})
        self._rows["texts"].append(
            {
                "id": f"text-{document_id}",
                "document_id": document_id,
                "content": "",
                "embedding": embedding or _vector(0),
            }
        )

    def sentence(
        self,
        document_id: str,
        sentence_id: str,
        content: str = "text",
        *,
        tf_idf: float = 1.0,
        similarity: float = 0.0,
        embedding: list[float] | None = None,
        type_: str = "sentence",
        is_stopword: bool = False,
        inside: str | None = None,
    ) -> None:
        """Store an annotation, and its document if it is new. ``inside`` is the sentence of a mention."""
        if document_id not in self._documents:
            self.document(document_id)
        self._rows["text_annotations"].append(
            {
                "id": sentence_id,
                "document_id": document_id,
                "owner_id": f"text-{document_id}",
                "sentence_id": inside or sentence_id,
                "sentence_index": 0,
                "type": type_,
                "content": content,
                "is_stopword": is_stopword,
                "embedding": embedding or _vector(similarity),
                "tableoid": 0,
                "ctid": tf_idf,
            }
        )

    def topic(self, topic_id: int, name: str, sentences: dict[str, float] | None = None) -> None:
        """Store a topic. ``sentences`` are the similarities of its sentences, which must be stored already."""
        self._rows["topics"].append({"id": topic_id, "name": name})
        self._rows["sentence_topics"] += [
            {
                "document_id": self._document_of(sentence_id),
                "sentence_id": sentence_id,
                "topic_id": topic_id,
                "similarity": similarity,
            }
            for sentence_id, similarity in (sentences or {}).items()
        ]

    def entity(self, entity_id: int, sentences: dict[str, int] | None = None) -> None:
        """Store a KB entity. ``sentences`` are the numbers of its mentions in sentences that are stored already."""
        self._rows["kb_entities"].append({"id": entity_id, "canonical_name": f"Entity {entity_id}"})
        for sentence_id, count in (sentences or {}).items():
            document_id = self._document_of(sentence_id)
            for number in range(count):
                mention_id = f"{sentence_id}-{entity_id}-{number}"
                # Like a sentence that matches everything, except for its type.
                self.sentence(document_id, mention_id, "tax", similarity=1, type_="PERSON", inside=sentence_id)
                self._rows["kb_entity_mentions"].append(
                    {
                        "annotation_id": mention_id,
                        "document_id": document_id,
                        "kb_entity_id": entity_id,
                        "confidence": 1.0,
                    }
                )

    def _document_of(self, sentence_id: str) -> str:
        return next(row["document_id"] for row in self._rows["text_annotations"] if row["id"] == sentence_id)

    def post(self, *criteria: Criterion, **paging: int) -> Any:
        connection = self.session.connection
        for table, columns in _TABLES.items():
            connection.execute(f"CREATE OR REPLACE TABLE {table} ({columns})")
            if rows := self._rows[table]:
                connection.register("new_rows", pa.Table.from_pylist(rows))
                connection.execute(f"INSERT INTO {table} BY NAME SELECT * FROM new_rows")
                connection.unregister("new_rows")
        return self.client.post(URL, json={"criteria": criteria, **paging})

    def search(self, *criteria: Criterion, **paging: int) -> dict[str, Any]:
        response = self.post(*criteria, **paging)
        assert response.status_code == 200, response.text
        return response.json()


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> _FakeModel:
    model = _FakeModel()
    monkeypatch.setattr("lang3s.nlp.embedding.Embedder", model)
    monkeypatch.setattr(config, "search_min_similarity", 0.5)
    return model


@pytest.fixture
def corpus(monkeypatch: pytest.MonkeyPatch, model: _FakeModel) -> Iterator[_Corpus]:
    """An empty corpus. Its client is signed in as a user without any permission."""
    user = AuthedUser(user_id="user-1", role="user", permissions={})
    monkeypatch.setitem(main_app.dependency_overrides, require_auth, lambda: user)
    with duckdb.connect() as connection:
        # Without a ``with`` block the app's lifespan, which needs a database, does not run.
        corpus = _Corpus(connection, TestClient(main_app, raise_server_exceptions=False), model)
        session: Any = corpus.session
        repository = DocumentSearchRepository(session)
        monkeypatch.setitem(main_app.dependency_overrides, get_document_search_repository, lambda: repository)
        yield corpus


def _text(q: str, mode: str = "keyword", **other: Any) -> Criterion:
    return {"type": "text", "q": q, "mode": mode, **other}


def _topic(name: str, **other: Any) -> Criterion:
    return {"type": "topic", "name": name, **other}


def _entity(entity_id: int, **other: Any) -> Criterion:
    return {"type": "kb_entity", "kb_entity_id": entity_id, **other}


def _like_document(document_id: str, **other: Any) -> Criterion:
    return {"type": "similar_document", "document_id": document_id, **other}


def _like_sentence(sentence_id: str, **other: Any) -> Criterion:
    return {"type": "similar_sentence", "sentence_id": sentence_id, **other}


def _ids(body: dict[str, Any]) -> list[str]:
    return [item["id"] for item in body["items"]]


def _matched(body: dict[str, Any]) -> dict[str, list[int]]:
    """The positions of the criteria that each document matched."""
    return {item["id"]: item["matched"] for item in body["items"]}


def _sentences(body: dict[str, Any]) -> dict[str, dict[str, list[int]]]:
    """The positions of the criteria of each sentence of each document."""
    return {
        item["id"]: {sentence["id"]: sentence["criteria"] for sentence in item["sentences"]} for item in body["items"]
    }


# ---------------------------------------------------------------------------------------------------------------------
# What each criterion matches, and in which order
# ---------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
def test_text_ranks_a_document_by_its_best_sentence(corpus: _Corpus, mode: str):
    # Together, the sentences of "a" have the higher score.
    for number in range(4):
        corpus.sentence("a", f"a{number}", "tax", tf_idf=4 - number / 10, similarity=0.8 - number / 100)
    corpus.sentence("b", "b0", "weather")
    corpus.sentence("b", "b1", "a tax", tf_idf=5, similarity=0.9)
    corpus.sentence("c", "c0", "weather")

    body = corpus.search(_text("tax", mode))

    assert _ids(body) == ["b", "a"]
    assert [item["score"] for item in body["items"]] == pytest.approx([1 / 61, 1 / 62])
    assert body["total"] == 2


def test_text_uses_the_mode_and_the_query_syntax_of_sentence_search(corpus: _Corpus):
    corpus.sentence("both", "s1", "tax and budget", similarity=0.9)
    corpus.sentence("keyword", "s2", "tax and budget")
    corpus.sentence("meaning", "s3", "levy", similarity=0.9)
    corpus.sentence("excluded", "s4", "tax, budget and war", similarity=0.9)
    # Each condition is for one sentence and not for the whole document.
    corpus.sentence("apart", "s5", "tax")
    corpus.sentence("apart", "s6", "budget")
    corpus.sentence("unsearchable", "s7", "tax and budget", similarity=0.9, is_stopword=True)
    corpus.sentence("unsearchable", "s8", "tax and budget", similarity=0.9, type_="PERSON")

    q = "tax AND budget NOT war"
    assert set(_ids(corpus.search(_text(q, "keyword")))) == {"both", "keyword"}
    assert set(_ids(corpus.search(_text(q, "semantic")))) == {"both", "meaning"}
    default = corpus.search({"type": "text", "q": q})
    assert default["items"][0]["id"] == "both"
    assert set(_ids(default)) == {"both", "keyword", "meaning"}
    assert set(corpus.model.texts) == {"tax budget"}


def test_topic_counts_each_sentence_once(corpus: _Corpus):
    for id_ in ("a1", "b1", "b2", "c1", "d1"):
        corpus.sentence(id_[0], id_)
    # Two topics can have the same name.
    corpus.topic(1, "Taxes", {"a1": 0.9, "b1": 0.5, "c1": 0.6})
    corpus.topic(2, "Taxes", {"a1": 0.8, "b2": 0.5})
    corpus.topic(3, "Taxes", {"a1": 0.7})
    corpus.topic(4, "taxes", {"d1": 0.9})
    corpus.topic(5, "Taxes and budget", {"d1": 0.9})

    body = corpus.search(_topic("Taxes"))

    assert _ids(body) == ["b", "a", "c"]
    assert [item["score"] for item in body["items"]] == pytest.approx([1 / 61, 1 / 62, 1 / 62])


def test_kb_entity_counts_each_mention(corpus: _Corpus):
    for id_ in ("a1", "a2", "b1", "c1"):
        corpus.sentence(id_[0], id_)
    corpus.entity(7, {"a1": 1, "a2": 1, "b1": 3})
    corpus.entity(8, {"a1": 5, "c1": 1})

    assert _ids(corpus.search(_entity(7))) == ["b", "a"]


def test_similar_document_ranks_by_the_similarity_of_the_documents(corpus: _Corpus):
    corpus.document("example", embedding=_vector(1))
    corpus.document("close", embedding=_vector(0.7))
    corpus.document("closest", embedding=_vector(0.9))
    corpus.document("far", embedding=_vector(0.4))
    corpus.document("empty", embedding=[0.0, 0.0])
    # Only the sentences of this one are similar.
    corpus.sentence("other", "s1", similarity=1)

    assert _ids(corpus.search(_like_document("example"))) == ["closest", "close"]


def test_similar_sentence_ranks_by_the_closest_sentence(corpus: _Corpus):
    corpus.sentence("example", "e1", similarity=1)
    # Another sentence of the same document is no result either.
    corpus.sentence("example", "e2", similarity=0.95)
    for number in range(3):
        corpus.sentence("close", f"c{number}", similarity=0.8 - number / 100)
    corpus.sentence("closest", "d1", similarity=0.1)
    corpus.sentence("closest", "d2", similarity=0.9)
    corpus.sentence("far", "f1", similarity=0.4)
    # The similarity to this one is NaN, which Postgres sorts above every number.
    corpus.sentence("empty", "n1", embedding=[0.0, 0.0])
    corpus.sentence("unsearchable", "u1", similarity=0.9, is_stopword=True)
    corpus.sentence("unsearchable", "u2", similarity=0.9, type_="PERSON")

    body = corpus.search(_like_sentence("e1"))

    assert _ids(body) == ["closest", "close"]
    # The embedding is stored.
    assert corpus.model.texts == []


@pytest.mark.parametrize("criterion", [_like_document("example"), _like_sentence("s-example")])
def test_an_example_is_left_out_of_its_own_criterion_only(corpus: _Corpus, criterion: Criterion):
    for document_id in ("example", "other"):
        corpus.document(document_id, embedding=_vector(1))
        corpus.sentence(document_id, f"s-{document_id}", "tax", similarity=1)

    assert _matched(corpus.search(criterion)) == {"other": [0]}
    assert _matched(corpus.search(criterion, _text("tax"))) == {"other": [0, 1], "example": [1]}
    assert _matched(corpus.search(criterion | {"required": True}, _text("tax"))) == {"other": [0, 1]}


@pytest.mark.parametrize(
    "criterion",
    [_text("tax"), _text("tax", "hybrid"), _topic("Taxes"), _entity(1)],
    ids=["keyword", "hybrid", "topic", "kb_entity"],
)
def test_matches_by_keyword_topic_and_entity_are_complete(corpus: _Corpus, criterion: Criterion):
    ids = [f"s{number:04}" for number in range(1_100)]
    for id_ in ids:
        corpus.sentence(f"d-{id_}", id_, "tax")
    corpus.sentence("other", "other", "weather")
    corpus.topic(1, "Taxes", dict.fromkeys(ids, 0.9) if criterion["type"] == "topic" else None)
    corpus.entity(1, dict.fromkeys(ids, 1) if criterion["type"] == "kb_entity" else None)

    body = corpus.search(criterion, cursor=11, limit=100)

    assert body["total"] == 1_100
    assert _ids(body) == [f"d-{id_}" for id_ in ids[1_000:]]


@pytest.mark.parametrize(
    "criterion",
    [_text("tax", "semantic"), _text("tax", "hybrid"), _like_document("example"), _like_sentence("s-example")],
    ids=["semantic", "hybrid", "similar_document", "similar_sentence"],
)
def test_matches_by_similarity_are_the_closest_200_documents(corpus: _Corpus, criterion: Criterion):
    if criterion["type"] != "text":
        corpus.document("example", embedding=_vector(1))
        corpus.sentence("example", "s-example", similarity=1)
    for number in reversed(range(205)):
        corpus.document(f"d{number:03}", embedding=_vector(0.99 - number / 1_000))
        # Two sentences each, so there are more than 200 sentences.
        corpus.sentence(f"d{number:03}", f"s{number:03}-1", similarity=0.99 - number / 1_000)
        corpus.sentence(f"d{number:03}", f"s{number:03}-2", similarity=0.98 - number / 1_000)
    is_hybrid = criterion.get("mode") == "hybrid"
    if is_hybrid:
        for number in range(3):
            corpus.sentence(f"keyword{number}", f"k{number}", "tax")

    pages = [corpus.search(criterion, cursor=cursor, limit=100) for cursor in (1, 2, 3)]

    closest = [f"d{number:03}" for number in range(200)]
    keyword = [f"keyword{number}" for number in range(3)] if is_hybrid else []
    assert sorted(id_ for page in pages for id_ in _ids(page)) == closest + keyword
    assert [page["total"] for page in pages] == [200 + len(keyword)] * 3


@pytest.mark.parametrize("criterion", [_text("tax", "semantic"), _like_sentence("e")], ids=["text", "similar_sentence"])
@pytest.mark.parametrize(("count", "expected"), [(990, ["a", "b"]), (1_010, ["a"])])
def test_documents_come_from_the_closest_1000_sentences(
    corpus: _Corpus, criterion: Criterion, count: int, expected: list[str]
):
    # A search does not find this sentence, but it can be an example.
    corpus.sentence("example", "e", embedding=_vector(1), is_stopword=True)
    for number in range(count):
        corpus.sentence("a", f"a{number}", similarity=0.9)
    corpus.sentence("b", "b", similarity=0.6)

    assert _ids(corpus.search(criterion)) == expected


def test_the_document_of_an_example_sentence_does_not_use_up_the_closest_1000(corpus: _Corpus):
    for number in range(1_010):
        corpus.sentence("example", f"e{number}", similarity=1)
    corpus.sentence("other", "o", similarity=0.6)

    assert _ids(corpus.search(_like_sentence("e0"))) == ["other"]


# ---------------------------------------------------------------------------------------------------------------------
# Several criteria
# ---------------------------------------------------------------------------------------------------------------------


def _mixed_corpus(corpus: _Corpus) -> list[Criterion]:
    """Four documents, and criteria that match "a" and "b", "b" and "c", and "b" and "d"."""
    for id_ in ("a", "b", "c", "d"):
        corpus.sentence(id_, f"s-{id_}", "tax" if id_ in "ab" else "weather")
    corpus.topic(1, "Energy", {"s-b": 0.9, "s-c": 0.9})
    corpus.entity(1, {"s-b": 1, "s-d": 2})
    return [_text("tax"), _topic("Energy"), _entity(1)]


@pytest.mark.parametrize(
    ("required", "matched"),
    [
        ((), {"b": [0, 1, 2], "a": [0], "c": [1], "d": [2]}),
        ((0,), {"b": [0, 1, 2], "a": [0]}),
        ((2,), {"b": [0, 1, 2], "d": [2]}),
        ((0, 1), {"b": [0, 1, 2]}),
    ],
)
def test_documents_match_any_criterion_or_all_required_ones(
    corpus: _Corpus, required: tuple[int, ...], matched: dict[str, list[int]]
):
    criteria = _mixed_corpus(corpus)
    for position in required:
        criteria[position]["required"] = True

    body = corpus.search(*criteria)

    assert _matched(body) == matched
    assert (body["total"], body["missing"]) == (len(matched), [])


def test_equal_ranks_are_ordered_by_other_criteria_and_then_by_id(corpus: _Corpus):
    for id_ in ("c", "a", "d", "b"):
        corpus.sentence(id_, f"s-{id_}", "budget" if id_ == "d" else "weather")
    corpus.topic(1, "Energy", {"s-a": 0.6, "s-b": 0.7, "s-c": 0.8, "s-d": 0.5})

    assert _ids(corpus.search(_topic("Energy"), _text("budget"))) == ["d", "a", "b", "c"]
    # The other criterion changes the order, but not which documents match.
    assert _ids(corpus.search(_topic("Energy", required=True), _text("budget"))) == ["d", "a", "b", "c"]


# ---------------------------------------------------------------------------------------------------------------------
# Common words
# ---------------------------------------------------------------------------------------------------------------------


def _add_sentences(corpus: _Corpus, language: str | None, count: int, content: str, **other: Any) -> None:
    """Store ``count`` sentences in one more document."""
    document_id = f"{language} {content} {other}"
    corpus.document(document_id, language=language)
    for number in range(count):
        corpus.sentence(document_id, f"{document_id} {number}", content, **other)


def _is_common(corpus: _Corpus, word: str) -> bool:
    """Whether a search for ``word`` and "budget" leaves out a document that has only ``word``."""
    corpus.sentence("target", "target", "budget")
    ids = _ids(corpus.search(_text(f"{word} budget")))
    assert "target" in ids
    return len(ids) == 1


@pytest.mark.parametrize(
    ("with_word", "without_word", "unsearchable", "is_common"),
    [
        pytest.param(101, 899, {}, True, id="more than 10%"),
        pytest.param(100, 900, {}, False, id="exactly 10%"),
        pytest.param(998, 1, {}, False, id="999 sentences"),
        # Sentences that no search finds do not count, neither for the language nor for the word.
        pytest.param(998, 1, {"the": 50, "x": 50}, False, id="999 searchable sentences"),
        pytest.param(95, 905, {"the": 50}, False, id="word in unsearchable sentences"),
        pytest.param(105, 895, {"x": 500}, True, id="other unsearchable sentences"),
    ],
)
def test_a_word_in_more_than_a_tenth_of_1000_sentences_is_common(
    corpus: _Corpus, with_word: int, without_word: int, unsearchable: dict[str, int], is_common: bool
):
    _add_sentences(corpus, "en", with_word, "The minister")
    # One sentence of this language is in the target document.
    _add_sentences(corpus, "en", without_word - 1, "a party")
    for content, count in unsearchable.items():
        _add_sentences(corpus, "en", count, content, is_stopword=True)
        _add_sentences(corpus, "en", count, content, type_="PERSON")

    assert _is_common(corpus, "the") is is_common


@pytest.mark.parametrize(
    ("counts", "is_common"),
    [
        # 4% of all sentences, but 15% of the Spanish ones.
        pytest.param({"en": (0, 3_000), "es": (150, 850)}, True, id="common in Spanish, corpus mostly English"),
        pytest.param({"en": (0, 3_000), None: (150, 850)}, True, id="common in documents without a language"),
        pytest.param({"en": (0, 3_000), "es": (150, 349)}, False, id="too few Spanish sentences"),
        pytest.param({"en": (80, 1_000), "es": (80, 1_000)}, False, id="common in no language"),
    ],
)
def test_common_words_are_counted_in_each_language(
    corpus: _Corpus, counts: dict[str | None, tuple[int, int]], is_common: bool
):
    for language, (with_word, without_word) in counts.items():
        _add_sentences(corpus, language, with_word, "el ministro")
        _add_sentences(corpus, language, without_word, "party")

    assert _is_common(corpus, "el") is is_common


@pytest.fixture
def common_corpus(corpus: _Corpus) -> _Corpus:
    """A corpus in which "the" and "of" are common. Its documents are named after their words."""
    _add_sentences(corpus, "en", 200, "the")
    _add_sentences(corpus, "en", 200, "of")
    _add_sentences(corpus, "en", 600, "weather")
    for content in ("tax", "the tax", "budget"):
        corpus.sentence(content, content, content)
    return corpus


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("the tax", {"tax", "the tax"}),
        ("THE tax? of", {"tax", "the tax"}),
        ("the tax budget", {"tax", "the tax", "budget"}),
        ("the tax NOT budget", {"tax", "the tax"}),
        # Words in quotes or joined by AND are never common.
        ('"the" tax', {"en the {}", "tax", "the tax"}),
        ("the AND tax", {"the tax"}),
        # If all words are common, all are used.
        ("the", {"en the {}", "the tax"}),
        ("the of", {"en the {}", "en of {}", "the tax"}),
    ],
)
def test_common_words_alone_are_no_keyword_match(common_corpus: _Corpus, q: str, expected: set[str]):
    assert set(_ids(common_corpus.search(_text(q)))) == expected


def test_common_words_count_towards_the_rank(common_corpus: _Corpus):
    """Only PGroonga can rank by them, so this checks the query that it gets."""
    common_corpus.search(_text("the tax"), _text("budget of"))

    for q, common in (("the tax", {"the"}), ("budget of", {"of"})):
        assert parse_query(q, common=common).pgroonga in common_corpus.session.values


def test_common_words_do_not_limit_matches_by_meaning(common_corpus: _Corpus):
    common_corpus.sentence("the close", "s1", "the", similarity=0.9)

    body = common_corpus.search(_text("the tax", "hybrid"))

    assert set(_ids(body)) == {"tax", "the tax", "the close"}


def test_each_statement_looks_up_at_most_one_common_word(common_corpus: _Corpus):
    """Postgres ran out of memory when one statement looked up all words of a large request."""
    body = common_corpus.search(_text("the tax"), _text("budget of"))

    assert set(_ids(body)) == {"tax", "the tax", "budget"}
    statements = [entry for entry in common_corpus.session.log if isinstance(entry, str)]
    search = next(index for index, statement in enumerate(statements) if "pgroonga_condition" in statement)
    lookups = [statement.count("&@~") for statement in statements[:search] if "&@~" in statement]
    assert lookups
    assert max(lookups) == 1


def _statements(corpus: _Corpus) -> list[str]:
    return [entry for entry in corpus.session.log if isinstance(entry, str)]


def _lookups(corpus: _Corpus) -> list[str]:
    """The statements that look up whether a word is common."""
    return [sql for sql in _statements(corpus) if "&@~" in sql and "pgroonga_condition" not in sql]


def test_a_word_in_several_cases_is_looked_up_once(common_corpus: _Corpus):
    body = common_corpus.search(_text("The tax"), _text("THE budget the"))

    # A spelling that is not treated as common would match the document that has only "the".
    assert set(_ids(body)) == {"tax", "the tax", "budget"}
    # "the", "tax" and "budget"
    assert len(_lookups(common_corpus)) == 3


@pytest.mark.parametrize(
    ("seconds", "is_in_time"),
    [
        pytest.param(1.6, True, id="8 seconds in total"),
        pytest.param(4.0, False, id="12 seconds after three of five words"),
    ],
)
def test_all_common_word_lookups_share_one_time_limit(
    common_corpus: _Corpus, monkeypatch: pytest.MonkeyPatch, seconds: float, is_in_time: bool
):
    """Each lookup takes ``seconds``, which is below the limit of a single statement."""
    clock = SimpleNamespace(monotonic=lambda: 1_000 + seconds * len(_lookups(common_corpus)))
    monkeypatch.setattr("lang3s.services.domain.search.common_words.time", clock, raising=False)

    response = common_corpus.post(_text("the tax of"), _text("budget weather"))

    has_searched = any("pgroonga_condition" in sql for sql in _statements(common_corpus))
    if is_in_time:
        assert response.status_code == 200, response.text
        assert len(_lookups(common_corpus)) == 5
        assert has_searched
    else:
        assert response.status_code == 503, response.text
        assert "The search took too long" in response.text
        assert 0 < len(_lookups(common_corpus)) < 5
        assert not has_searched


def test_common_words_are_looked_up_only_for_a_search_by_keyword(common_corpus: _Corpus):
    common_corpus.topic(1, "the")

    common_corpus.search(_text("the tax", "semantic"), _topic("the"))

    statements = [entry for entry in common_corpus.session.log if isinstance(entry, str)]
    assert statements
    assert not any("&@" in statement for statement in statements)


# ---------------------------------------------------------------------------------------------------------------------
# The sentences of a result
# ---------------------------------------------------------------------------------------------------------------------


def _add_ranked(corpus: _Corpus) -> None:
    """Document "d" with the sentences s1 to s5. s4 is the best one for every criterion, then s2, s5, s3 and s1."""
    corpus.sentence("example", "e", "weather", similarity=1, is_stopword=True)
    best_first = ["s4", "s2", "s5", "s3", "s1"]
    for rank, id_ in enumerate(best_first):
        corpus.sentence("d", id_, "tax", tf_idf=9 - rank, similarity=0.9 - rank / 100)
    corpus.sentence("d", "s0", "weather", tf_idf=99)
    # Both topics have the same name, so s4 is in the list twice.
    corpus.topic(1, "Energy", {id_: 0.9 - rank / 100 for rank, id_ in enumerate(best_first)})
    corpus.topic(2, "Energy", {"s4": 0.95})
    corpus.entity(1, {id_: 5 - rank for rank, id_ in enumerate(best_first)})


@pytest.mark.parametrize(
    "criterion",
    [
        _text("tax", "keyword"),
        _text("tax", "semantic"),
        _text("tax", "hybrid"),
        _topic("Energy"),
        _entity(1),
        _like_sentence("e"),
    ],
    ids=["keyword", "semantic", "hybrid", "topic", "kb_entity", "similar_sentence"],
)
def test_a_result_has_its_3_best_sentences(corpus: _Corpus, criterion: Criterion):
    _add_ranked(corpus)

    [item] = corpus.search(criterion)["items"]

    assert sorted(sentence["id"] for sentence in item["sentences"]) == ["s2", "s4", "s5"]
    assert all(sentence["criteria"] == [0] for sentence in item["sentences"])


def test_equally_good_sentences_are_chosen_by_id(corpus: _Corpus):
    for id_ in ("s4", "s1", "s5", "s3", "s2"):
        corpus.sentence("d", id_, "tax")

    assert _sentences(corpus.search(_text("tax"))) == {"d": {"s1": [0], "s2": [0], "s3": [0]}}


def test_sentences_cover_as_many_criteria_as_possible(corpus: _Corpus):
    # The best sentences for "tax" match nothing else.
    for id_ in ("t1", "t2"):
        corpus.sentence("d", id_, "tax", tf_idf=9)
    corpus.sentence("d", "t3", "tax and war", tf_idf=8)
    corpus.sentence("d", "u1", "budget")
    corpus.sentence("d", "v1", "weather")
    corpus.topic(1, "Energy", {"v1": 0.5})

    body = corpus.search(_text("tax"), _text("budget"), _text("war"), _topic("Energy"))

    assert _matched(body) == {"d": [0, 1, 2, 3]}
    assert _sentences(body) == {"d": {"t3": [0, 2], "u1": [1], "v1": [3]}}


def test_a_sentence_names_criteria_for_which_others_are_better(corpus: _Corpus):
    for id_ in ("s1", "s2", "s3"):
        corpus.sentence("d", id_, "weather")
    corpus.sentence("d", "s4", "budget")
    # s4 is only the fourth best sentence for the topic.
    corpus.topic(1, "Energy", {"s1": 0.9, "s2": 0.8, "s3": 0.7, "s4": 0.6})

    body = corpus.search(_text("budget"), _topic("Energy"))

    assert _sentences(body) == {"d": {"s1": [1], "s2": [1], "s4": [0, 1]}}


def test_sentences_belong_to_their_document_and_match_themselves(corpus: _Corpus):
    corpus.sentence("a", "a1", "tax", similarity=0.9)
    corpus.sentence("a", "a2", "weather", similarity=0.4)
    corpus.sentence("b", "b1", "levy", similarity=0.8)
    corpus.sentence("b", "b2", "weather")
    corpus.sentence("c", "c1", "tax")
    corpus.sentence("c", "c2", "weather")
    corpus.entity(1, {"b2": 1, "c1": 1})

    body = corpus.search(_text("tax", "hybrid"), _entity(1))

    assert _sentences(body) == {"a": {"a1": [0]}, "b": {"b1": [0], "b2": [1]}, "c": {"c1": [0, 1]}}


def test_a_match_by_similar_document_has_no_sentences(corpus: _Corpus):
    corpus.document("example", embedding=_vector(1))
    for id_ in ("a", "b"):
        corpus.document(id_, embedding=_vector(0.9))
        corpus.sentence(id_, f"s-{id_}", "tax" if id_ == "b" else "weather", similarity=0.9)

    body = corpus.search(_like_document("example"), _text("tax"))

    assert _matched(body) == {"a": [0], "b": [0, 1]}
    assert _sentences(body) == {"a": {}, "b": {"s-b": [1]}}


@pytest.mark.parametrize(
    ("criteria", "marked"),
    [
        pytest.param([_text("tax")], "\U0001f600 [Tax] and [tax], not taxes", id="one criterion"),
        pytest.param(
            [_text('"prime minister"'), _text("minister OR spoke")],
            "A [prime minister] [spoke]",
            id="overlapping ranges of two criteria",
        ),
        # The second criterion also needs "war", so it matched this sentence by meaning only.
        pytest.param(
            [_text("climate"), _text('"climate tax" AND tax AND war', "hybrid")],
            "[climate] tax",
            id="one of two criteria",
        ),
        pytest.param([_text('"a tax" tax', "semantic")], "A tax", id="semantic"),
        pytest.param([_topic("tax"), _entity(1), _like_sentence("e")], "A tax", id="other types"),
    ],
)
def test_ranges_are_the_keyword_matches_of_all_criteria(corpus: _Corpus, criteria: list[Criterion], marked: str):
    """``marked`` is the sentence with its expected ranges in square brackets."""
    content = re.sub(r"[\[\]]", "", marked)
    corpus.sentence("example", "e", "weather", similarity=1, is_stopword=True)
    corpus.sentence("d", "s", content, similarity=0.9)
    corpus.topic(1, "tax", {"s": 0.9})
    corpus.entity(1, {"s": 1})

    [item] = corpus.search(*criteria)["items"]

    [sentence] = item["sentences"]
    assert sentence["text"] == content
    assert sentence["criteria"] == list(range(len(criteria)))
    expected = [
        {"start": match.start() - 2 * index, "end": match.end() - 2 * (index + 1)}
        for index, match in enumerate(re.finditer(r"\[.*?\]", marked))
    ]
    assert sentence["ranges"] == expected


@pytest.mark.parametrize(
    ("criteria", "expected"),
    [
        pytest.param([_text("the tax")], {"the tax": ["tax"], "the tax budget": ["tax"]}, id="ignored"),
        # Only "the tax" matches the second criterion too.
        pytest.param(
            [_text("the tax"), _text('"the" NOT budget')],
            {"the tax": ["the", "tax"], "the tax budget": ["tax"]},
            id="quoted in another criterion",
        ),
    ],
)
def test_ranges_leave_out_common_words_that_no_matching_criterion_uses(
    common_corpus: _Corpus, criteria: list[Criterion], expected: dict[str, list[str]]
):
    """``expected`` has the text that the ranges cover in each sentence."""
    common_corpus.sentence("the tax budget", "the tax budget", "the tax budget")

    sentences = [sentence for item in common_corpus.search(*criteria)["items"] for sentence in item["sentences"]]

    marked = {
        sentence["text"]: [sentence["text"][each["start"] : each["end"]] for each in sentence["ranges"]]
        for sentence in sentences
    }
    assert {text: marked[text] for text in expected} == expected


# ---------------------------------------------------------------------------------------------------------------------
# Missing examples
# ---------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "criterion",
    [
        pytest.param(_topic("energy"), id="topic in another case"),
        pytest.param(_topic("Ener\x00gy"), id="topic with NUL"),
        pytest.param(_entity(2), id="entity"),
        pytest.param(_entity(2**31), id="entity above the range"),
        pytest.param(_entity(-(2**31) - 1), id="entity below the range"),
        pytest.param(_entity(2**80), id="entity above 64 bits"),
        pytest.param(_like_document("nowhere"), id="document"),
        pytest.param(_like_document("a\x00"), id="document with NUL"),
        pytest.param(_like_sentence("nowhere"), id="sentence"),
        pytest.param(_like_sentence("s-a\x00"), id="sentence with NUL"),
        pytest.param(_like_sentence("s-a-1-0"), id="annotation that is no sentence"),
    ],
)
def test_a_missing_example_matches_nothing_and_is_listed(corpus: _Corpus, criterion: Criterion):
    for id_ in ("a", "b"):
        corpus.document(id_, embedding=_vector(1))
        corpus.sentence(id_, f"s-{id_}", "tax", similarity=1)
    corpus.topic(1, "Energy", {"s-a": 0.9})
    corpus.entity(1, {"s-a": 1})
    nothing = {"items": [], "total": 0, "total_pages": 0, "next_cursor": None, "previous_cursor": None}

    assert corpus.search(criterion) == nothing | {"missing": [0]}
    body = corpus.search(criterion, _text("tax"), criterion)
    assert _matched(body) == {"a": [1], "b": [1]}
    assert body["missing"] == [0, 2]
    # One that is required makes the result empty, whatever else matches.
    assert corpus.search(_text("tax"), criterion | {"required": True}) == nothing | {"missing": [1]}
    assert corpus.search(_text("tax", required=True), criterion | {"required": True}) == nothing | {"missing": [1]}


def test_an_example_without_matches_is_not_missing(corpus: _Corpus):
    corpus.document("example", embedding=[0.0, 0.0])
    corpus.sentence("example", "e", "weather", embedding=[0.0, 0.0])
    corpus.sentence("other", "o", "weather", similarity=1)
    corpus.topic(1, "Energy")
    corpus.entity(1)

    body = corpus.search(_topic("Energy"), _entity(1), _like_document("example"), _like_sentence("e"), _text("tax"))

    assert (body["items"], body["total"], body["missing"]) == ([], 0, [])


# ---------------------------------------------------------------------------------------------------------------------
# Settings and time limit
# ---------------------------------------------------------------------------------------------------------------------

_KEYWORD_SETTINGS = {"&@~": {("enable_seqscan", "off")}}
_SIMILARITY_SETTINGS = {"<=>": {("hnsw.ef_search", "1000"), ("hnsw.iterative_scan", "strict_order")}}


@pytest.mark.parametrize(
    ("criterion", "settings_before"),
    [
        (_text("tax"), _KEYWORD_SETTINGS),
        (_text("tax", "semantic"), _SIMILARITY_SETTINGS),
        # An excluded term has to be looked up in the keyword index too.
        (_text("tax NOT war", "semantic"), _KEYWORD_SETTINGS | _SIMILARITY_SETTINGS),
        (_text("tax", "hybrid"), _KEYWORD_SETTINGS | _SIMILARITY_SETTINGS),
        (_like_document("d"), _SIMILARITY_SETTINGS),
        (_like_sentence("s"), _SIMILARITY_SETTINGS),
    ],
)
def test_settings_come_first_and_end_with_the_transaction(
    corpus: _Corpus, criterion: Criterion, settings_before: dict[str, set[tuple[str, str]]]
):
    corpus.sentence("d", "s", "tax", similarity=1)

    corpus.search(criterion)

    log = corpus.session.log
    for operator, settings in settings_before.items():
        first_use = next(index for index, entry in enumerate(log) if isinstance(entry, str) and operator in entry)
        assert settings <= {entry[:2] for entry in log[:first_use] if isinstance(entry, tuple)}
    first_search = next(index for index, entry in enumerate(log) if isinstance(entry, str))
    before_search = {entry[:2] for entry in log[:first_search] if isinstance(entry, tuple)}
    assert before_search & {("statement_timeout", "10s"), ("statement_timeout", "10000")}
    assert ("jit", "off") in before_search
    # Otherwise the settings would stay on the pooled connection for other requests.
    assert all(entry[2] for entry in log if isinstance(entry, tuple))


@pytest.mark.parametrize(("sqlstate", "status"), [("57014", 503), ("42P01", 500)])
@pytest.mark.parametrize(
    "statement",
    [
        pytest.param("", id="first statement"),
        pytest.param("metadata", id="common words"),
        pytest.param("<=>", id="search"),
        pytest.param("pgroonga_match_positions_character", id="sentences"),
    ],
)
def test_only_a_search_over_the_time_limit_is_unavailable(corpus: _Corpus, statement: str, sqlstate: str, status: int):
    corpus.sentence("d", "s", "tax", similarity=1)
    driver_error = Exception("canceling statement due to statement timeout")
    driver_error.sqlstate = sqlstate  # type: ignore[attr-defined]
    corpus.session.failure = (DBAPIError("SELECT content FROM text_annotations", {}, driver_error), statement)

    response = corpus.post(_text("tax", "hybrid"))

    assert response.status_code == status
    assert re.search(r"SELECT|text_annotations|canceling|57014|42P01", response.text) is None, response.text


# ---------------------------------------------------------------------------------------------------------------------
# The route
# ---------------------------------------------------------------------------------------------------------------------


def test_response_has_every_field(corpus: _Corpus):
    corpus.sentence("d1", "s1", "Tax <b>cut</b>")
    corpus.sentence("d2", "s2", "Levy")
    corpus.topic(1, "Energy", {"s1": 0.9, "s2": 0.8})

    body = corpus.search(_text("tax"), _topic("Energy"), _topic("nowhere"))

    for item in body["items"]:
        item["score"] = round(item["score"], 9)
    assert body == {
        "items": [
            {
                "id": "d1",
                "title": "Title d1",
                "score": round(2 / 61, 9),
                "matched": [0, 1],
                "sentences": [
                    {"id": "s1", "text": "Tax <b>cut</b>", "criteria": [0, 1], "ranges": [{"start": 0, "end": 3}]}
                ],
            },
            {
                "id": "d2",
                "title": "Title d2",
                "score": round(1 / 61, 9),
                "matched": [1],
                "sentences": [{"id": "s2", "text": "Levy", "criteria": [1], "ranges": []}],
            },
        ],
        "total": 2,
        "total_pages": 1,
        "next_cursor": None,
        "previous_cursor": None,
        "missing": [2],
    }


@pytest.mark.parametrize(
    ("cursor", "total", "numbers", "page"),
    [
        (1, 12, range(0, 5), {"total": 12, "total_pages": 3, "next_cursor": 2, "previous_cursor": None}),
        (2, 12, range(5, 10), {"total": 12, "total_pages": 3, "next_cursor": 3, "previous_cursor": 1}),
        (3, 12, range(10, 12), {"total": 12, "total_pages": 3, "next_cursor": None, "previous_cursor": 2}),
        (2, 10, range(5, 10), {"total": 10, "total_pages": 2, "next_cursor": None, "previous_cursor": 1}),
        # Past the last page, the way back leads to the last page.
        (9, 12, range(0), {"total": 12, "total_pages": 3, "next_cursor": None, "previous_cursor": 3}),
        (1, 0, range(0), {"total": 0, "total_pages": 0, "next_cursor": None, "previous_cursor": None}),
    ],
)
def test_paging(corpus: _Corpus, cursor: int, total: int, numbers: range, page: dict[str, int | None]):
    # Backwards, because all scores are equal and the id decides.
    for number in reversed(range(total)):
        corpus.sentence(f"d{number:02}", f"s{number:02}", "tax")

    body = corpus.search(_text("tax"), cursor=cursor, limit=5)

    assert [(item["id"], [sentence["id"] for sentence in item["sentences"]]) for item in body["items"]] == [
        (f"d{number:02}", [f"s{number:02}"]) for number in numbers
    ]
    assert {name: body[name] for name in page} == page


def test_a_page_has_25_documents_by_default(corpus: _Corpus):
    for number in range(26):
        corpus.sentence(f"d{number:02}", f"s{number:02}", "tax")

    body = corpus.search(_text("tax"))

    assert (len(body["items"]), body["next_cursor"]) == (25, 2)


@pytest.mark.parametrize("mode", ["hybrid", "semantic"])
def test_search_by_meaning_without_a_model_is_unavailable(corpus: _Corpus, mode: str):
    corpus.model.broken = True

    response = corpus.post(_text("tax"), _text("tax", mode))

    assert response.status_code == 503
    assert response.json()["code"] == 503
    assert response.json()["detail"]
    assert "/srv" not in response.text
    assert "nli_compressed" not in response.text


def test_other_criteria_do_not_need_the_model(corpus: _Corpus):
    corpus.model.broken = True
    criteria = _mixed_corpus(corpus)

    body = corpus.search(*criteria, _like_document("a"), _like_sentence("s-a"))

    assert body["total"] == 4


@pytest.mark.parametrize(
    ("body", "field"),
    [
        pytest.param({}, "criteria", id="no criteria field"),
        pytest.param({"criteria": []}, "criteria", id="no criteria"),
        pytest.param({"criteria": [_topic("Energy")] * 21}, "criteria", id="21 criteria"),
        pytest.param({"criteria": [{"type": "person", "name": "x"}]}, "criteria", id="unknown type"),
        pytest.param({"criteria": [{"name": "Energy"}]}, "criteria", id="no type"),
        pytest.param({"criteria": [{"type": "text"}]}, "q", id="no q"),
        pytest.param({"criteria": [{"type": "topic"}]}, "name", id="no name"),
        pytest.param({"criteria": [{"type": "kb_entity"}]}, "kb_entity_id", id="no entity"),
        pytest.param({"criteria": [{"type": "kb_entity", "kb_entity_id": "x"}]}, "kb_entity_id", id="entity is text"),
        pytest.param({"criteria": [{"type": "similar_document"}]}, "document_id", id="no document"),
        pytest.param({"criteria": [{"type": "similar_sentence"}]}, "sentence_id", id="no sentence"),
        pytest.param({"criteria": [_text("")]}, "q", id="empty q"),
        pytest.param({"criteria": [_text(" \t\n")]}, "q", id="q of whitespace"),
        pytest.param({"criteria": [_text("x" * 501)]}, "q", id="q too long"),
        pytest.param({"criteria": [_text("tax", "fuzzy")]}, "mode", id="unknown mode"),
        pytest.param({"criteria": [_text("tax", required="x")]}, "required", id="required is text"),
        pytest.param({"criteria": [_text("tax")], "cursor": 0}, "cursor", id="cursor 0"),
        pytest.param({"criteria": [_text("tax")], "limit": 101}, "limit", id="limit too large"),
    ],
)
def test_invalid_field_is_named(corpus: _Corpus, body: dict[str, Any], field: str):
    response = corpus.client.post(URL, json=body)

    assert response.status_code == 422
    assert re.search(rf"^body\.(.*\.)?{field}\b.*: ", response.json()["detail"]), response.text
    assert corpus.session.log == []
    assert corpus.model.texts == []


def test_20_criteria_and_500_characters_are_accepted(corpus: _Corpus):
    corpus.sentence("d", "s", "首" * 500)

    body = corpus.search(*[_topic("nowhere")] * 19, _text("首" * 500))

    assert _matched(body) == {"d": [19]}
    assert body["missing"] == list(range(19))


@pytest.mark.parametrize("mode", ["hybrid", "keyword", "semantic"])
@pytest.mark.parametrize("q", ['"prime minister', "tax AND", "NOT tax"])
def test_syntax_error_is_explained_with_its_position(corpus: _Corpus, q: str, mode: str):
    with pytest.raises(SearchQueryError) as error:
        parse_query(q)

    response = corpus.client.post(URL, json={"criteria": [_topic("Energy"), _text("tax", mode), _text(q, mode)]})

    assert response.status_code == 422
    assert response.json()["detail"] == f"criteria[2]: {error.value}"
    assert corpus.session.log == []
    assert corpus.model.texts == []


def test_request_without_a_token_is_unauthorized(corpus: _Corpus, model: _FakeModel, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delitem(main_app.dependency_overrides, require_auth)

    response = corpus.post(_text("tax", "hybrid"))

    assert response.status_code == 401
    assert corpus.session.log == []
    assert model.texts == []


def test_operation_id_names_the_generated_client_function():
    assert main_app.openapi()["paths"][URL]["post"]["operationId"] == "searchDocuments"
