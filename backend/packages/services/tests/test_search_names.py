"""Stories 207-topic-and-entity-search-api and 223-common-words-in-name-search: ``GET /search/kb-entities`` and
``GET /search/topics``.

Requests go to the real app, whose real repository runs on DuckDB. DuckDB understands SQL compiled for Postgres, has the
``<=>`` operator, and sorts NaN above every number as Postgres does. The few functions that only Postgres has are
replaced in ``_Session``.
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
from sqlalchemy.dialects.postgresql import asyncpg
from sqlalchemy.engine.result import IteratorResult, SimpleResultMetaData
from sqlalchemy.exc import DBAPIError

from lang3s.core import config
from lang3s.services.apps.main import app as main_app
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.search.names import NameSearchRepository
from lang3s.services.domain.search.query import SearchQueryError, parse_query
from lang3s.services.domain.search.router import get_name_search_repository

ENTITIES = "/search/kb-entities"
TOPICS = "/search/topics"

both_routes = pytest.mark.parametrize("url", [ENTITIES, TOPICS])


# ---------------------------------------------------------------------------------------------------------------------
# A database without Postgres
# ---------------------------------------------------------------------------------------------------------------------


def _vector(similarity: float) -> list[float]:
    """A unit vector with this cosine similarity to ``_vector(1)``, which is the embedding of every search text."""
    return [similarity, math.sqrt(1 - similarity**2)]


def _regexp_replace(text: str, pattern: str, replacement: str, flags: str) -> str:
    """Postgres' function, for patterns whose only character class is ``[:alnum:]``."""
    pattern = pattern.replace("[^[:alnum:]]", r"[\W_]").replace("[[:alnum:]]", r"[^\W_]")
    assert "[:" not in pattern, pattern
    return re.sub(pattern, replacement.replace(r"\&", r"\g<0>"), text, count=0 if "g" in flags else 1)


def _contains_word(content: str, query: str) -> bool:
    """PGroonga's ``&@~`` for a query of one quoted term. It matches whole words in any case."""
    term = re.sub(r"\\(.)", r"\1", query[1:-1])
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", content, re.IGNORECASE) is not None


def _replace_json_elements(sql: str) -> str:
    """Turn the table function ``jsonb_array_elements_text(x) AS name`` into ``unnest``."""
    while match := re.search(r"jsonb_array_elements_text\(([^()]*)\)(?: AS (\w+)(?!\w*\s*\())?", sql):
        table = match[2]
        # Without a list of columns, the column is called "value". A reference to only the alias means it as well.
        column = "value" if table and f"{table}.value" in sql else table
        alias = f" AS {table}({column})" if table else ""
        sql = f"{sql[: match.start()]}unnest(json_extract_string({match[1]}, '$[*]')){alias}{sql[match.end() :]}"
    return sql


_TABLES = {
    "kb_entities": (
        "id INTEGER, canonical_name VARCHAR, ontology_id INTEGER, ontology_path VARCHAR, aliases JSON, "
        "mention_count INTEGER, document_count INTEGER, embedding FLOAT[2]"
    ),
    "ontology": "id INTEGER, name VARCHAR, color VARCHAR",
    "topics": "id INTEGER, name VARCHAR, sentence_count INTEGER, document_count INTEGER, embedding FLOAT[2]",
    "sentence_topics": "document_id VARCHAR, sentence_id VARCHAR, topic_id INTEGER, similarity DOUBLE",
    "documents": "id VARCHAR, metadata JSON",
    "text_annotations": "document_id VARCHAR, type VARCHAR, content VARCHAR, is_stopword BOOLEAN",
}


class _Session:
    """The ``AsyncSession`` query methods, run on DuckDB.

    ``log`` holds the settings, as (name, value, transaction only), and the SQL of the other statements, in order.
    ``failure`` is an error to raise, and a part of the SQL that raises it.
    """

    def __init__(self, connection: duckdb.DuckDBPyConnection):
        self.connection = connection
        self.log: list[tuple[str, str, bool] | str] = []
        self.failure: tuple[DBAPIError, str] | None = None
        for name, function, parameters, result in (
            ("set_config", self._set_config, ["VARCHAR", "VARCHAR", "BOOLEAN"], "VARCHAR"),
            ("postgres_regexp_replace", _regexp_replace, ["VARCHAR"] * 4, "VARCHAR"),
            ("contains_word", _contains_word, ["VARCHAR", "VARCHAR"], "BOOLEAN"),
        ):
            connection.create_function(name, function, parameters, result)  # type: ignore[arg-type]

    def _set_config(self, name: str, value: str, is_local: bool) -> str:
        self.log.append((name, value, is_local))
        return value

    def _run(self, statement: Any) -> Any:
        compiled = statement.compile(dialect=asyncpg.dialect(), compile_kwargs={"render_postcompile": True})
        sql = str(compiled)
        values = [compiled.params[name] for name in compiled.positiontup or []]
        values = [value.to_list() if isinstance(value, HalfVector) else value for value in values]
        values = [list(value) if isinstance(value, tuple) else value for value in values]
        # Postgres refuses NUL.
        assert "\x00" not in "".join(map(str, values)), sql
        if "set_config" not in sql:
            self.log.append(sql)
            if self.failure is not None and self.failure[1] in sql:
                raise self.failure[0]
        # In DuckDB, FLOAT has only half the precision.
        sql = re.sub(r"\bFLOAT\b", "DOUBLE", sql)
        sql = re.sub(r"HALFVEC\(\d+\)", "FLOAT[2]", sql).replace("JSONB", "JSON")
        sql = re.sub(r"\bregexp_replace\(", "postgres_regexp_replace(", sql)
        sql = re.sub(r"(\S+) &@~ (CAST\([^()]*\))", r"contains_word(\1, \2)", sql)
        cursor = self.connection.execute(_replace_json_elements(sql), values)
        columns = cursor.description or []
        is_json = [str(column[1]) == "JSON" for column in columns]
        rows = [
            tuple(json.loads(value) if json_ and value else value for value, json_ in zip(row, is_json, strict=True))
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


class _Store:
    """The stored topics and entities, and a client of the real app that searches them. Ids count up from 1."""

    def __init__(self, connection: duckdb.DuckDBPyConnection, client: TestClient, model: _FakeModel):
        self.session = _Session(connection)
        self.client = client
        self.model = model
        self._rows: dict[str, list[dict[str, Any]]] = {name: [] for name in _TABLES}
        self._has_common_words = False

    def entity(
        self,
        name: str,
        *aliases: str,
        documents: int = 0,
        embedding: list[float] | None = None,
        ontology: tuple[int | None, str] = (None, "person"),
    ) -> None:
        self._rows["kb_entities"].append(
            {
                "id": len(self._rows["kb_entities"]) + 1,
                "canonical_name": name,
                "ontology_id": ontology[0],
                "ontology_path": ontology[1],
                "aliases": json.dumps(aliases),
                "mention_count": documents * 2,
                "document_count": documents,
                "embedding": embedding or _vector(0),
            }
        )

    def ontology(self, id_: int, name: str, color: str) -> None:
        self._rows["ontology"].append({"id": id_, "name": name, "color": color})

    def topic(self, name: str, *sentences: str, embedding: list[float] | None = None) -> None:
        """Store a topic. The id of a sentence starts with the letter of its document."""
        id_ = len(self._rows["topics"]) + 1
        self._rows["topics"].append(
            # The stored counts are out of date.
            {"id": id_, "name": name, "sentence_count": 99, "document_count": 99, "embedding": embedding or _vector(0)}
        )
        self._rows["sentence_topics"] += [
            {"document_id": sentence[0], "sentence_id": sentence, "topic_id": id_, "similarity": 0.9}
            for sentence in sentences
        ]

    def common_words(self) -> None:
        """Store sentences in which "the" and "of" are common words, and no others."""
        self._has_common_words = True

    def add(self, url: str, name: str, *aliases: str, documents: int = 0, embedding: list[float] | None = None) -> None:
        """Store what ``url`` searches: an entity or a topic. Only entities have ``aliases``."""
        if url == ENTITIES:
            self.entity(name, *aliases, documents=documents, embedding=embedding)
        else:
            self.topic(name, *(f"{chr(ord('a') + number)}1" for number in range(documents)), embedding=embedding)

    def get(self, url: str, **parameters: Any) -> Any:
        connection = self.session.connection
        for table, columns in _TABLES.items():
            connection.execute(f"CREATE OR REPLACE TABLE {table} ({columns})")
            if rows := self._rows[table]:
                connection.register("new_rows", pa.Table.from_pylist(rows))
                connection.execute(f"INSERT INTO {table} BY NAME SELECT * FROM new_rows")
                connection.unregister("new_rows")
        if self._has_common_words:
            connection.execute("""INSERT INTO documents VALUES ('a', '{"language": "en"}')""")
            connection.execute(
                "INSERT INTO text_annotations SELECT 'a', 'sentence', "
                "CASE WHEN i < 200 THEN 'the of' ELSE 'weather' END, false FROM range(1000) AS numbers(i)"
            )
        return self.client.get(url, params=parameters)

    def search(self, url: str, q: str, mode: str | None = "keyword", **paging: int) -> dict[str, Any]:
        response = self.get(url, q=q, **({"mode": mode} if mode else {}), **paging)
        assert response.status_code == 200, response.text
        return response.json()


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Store]:
    """An empty store. Its client is signed in as a user without any permission."""
    model = _FakeModel()
    monkeypatch.setattr("lang3s.nlp.embedding.Embedder", model)
    monkeypatch.setattr(config, "search_min_similarity", 0.5)
    user = AuthedUser(user_id="user-1", role="user", permissions={})
    monkeypatch.setitem(main_app.dependency_overrides, require_auth, lambda: user)
    with duckdb.connect() as connection:
        # Without a ``with`` block the app's lifespan, which needs a database, does not run.
        store = _Store(connection, TestClient(main_app, raise_server_exceptions=False), model)
        session: Any = store.session
        repository = NameSearchRepository(session)
        monkeypatch.setitem(main_app.dependency_overrides, get_name_search_repository, lambda: repository)
        yield store


def _names(body: dict[str, Any]) -> list[str]:
    return [item["canonical_name"] if "canonical_name" in item else item["name"] for item in body["items"]]


# ---------------------------------------------------------------------------------------------------------------------
# Matches by name
# ---------------------------------------------------------------------------------------------------------------------


@both_routes
@pytest.mark.parametrize(
    ("q", "documents", "expected"),
    [
        pytest.param(
            "angela merkel",
            {"Angela Merkel": 0, "Merkel, Angela": 1, "Angela Dorothea Merkel": 2, "Merkel": 3, "Angela Kasner": 4},
            ["Angela Merkel", "Angela Dorothea Merkel", "Merkel, Angela", "Merkel"],
            id="all three orders, and the same words in another order",
        ),
        pytest.param("tax", {"Tax b": 1, "Tax a": 1, "Tax c": 2}, ["Tax c", "Tax a", "Tax b"], id="equal documents"),
        pytest.param("merk ang", {"Angela Merkel": 0, "Merkel": 1}, ["Angela Merkel"], id="starts of words"),
        pytest.param("a an", {"Ann": 0, "Bob": 0}, ["Ann"], id="two starts of one word"),
        pytest.param(
            "what is the capital of france",
            {"France": 1, "Capital of France": 2, "Capital France": 3, "The cap": 3, "Hat is": 3, "Paris": 3},
            ["Capital of France", "France"],
            id="names in a question",
        ),
        pytest.param(
            "art",
            {"Art": 0, "Modern Arts": 1, "Bart Smith": 2, "Party": 2},
            ["Art", "Modern Arts"],
            id="inside a word",
        ),
        pytest.param("ÉCOLE", {"école": 0, "Ecole": 0}, ["école"], id="case is ignored but accents are not"),
        pytest.param(
            "jean claude",
            {"Jean-Claude": 0, "(Jean) 'Claude'!": 1, "Jean-Claude Juncker": 2, "Jeanclaude": 3},
            ["(Jean) 'Claude'!", "Jean-Claude", "Jean-Claude Juncker"],
            id="punctuation in names",
        ),
        pytest.param(
            "jean-cl",
            {"Jean Claude": 0, "Claude Jean": 1, "Jean Paul Clark": 1},
            ["Jean Claude"],
            id="a word with punctuation is a phrase",
        ),
        pytest.param("merkel $ +", {"Merkel": 0, "Merkel $": 1}, ["Merkel $", "Merkel"], id="words of only symbols"),
        pytest.param("merkel", {"Merkel": 0, "?!": 1, "": 1, " ": 1}, ["Merkel"], id="names without words"),
        pytest.param('"?!"', {"Merkel": 0, "?!": 1, "": 1}, [], id="no words in the query"),
        pytest.param(
            '"tax" AND (budget OR cut) NOT germany',
            {"Tax budget cut": 0, "Budget cut tax": 1, "And": 2, "Or": 2, "Not": 2, "Germany": 2},
            ["Tax budget cut", "Budget cut tax"],
            id="operators and quotes",
        ),
        pytest.param("merkel NOT angela", {"Merkel": 0, "Angela Merkel": 1}, ["Merkel", "Angela Merkel"], id="NOT"),
        pytest.param('"%"', {"Merkel": 0, "50%": 0}, [], id="only %"),
        pytest.param('"_"', {"Merkel": 0, "a_b": 0}, [], id="only _"),
        pytest.param("mer%l", {"Merkel": 0}, [], id="% in a word"),
        pytest.param("m_rkel", {"Merkel": 0}, [], id="_ in a word"),
        pytest.param("mer\\kel", {"Merkel": 0}, [], id="\\ in a word"),
        pytest.param("50%_off\\", {"50%_off\\": 0, "50 xoff": 1}, ["50%_off\\"], id="all special characters"),
        pytest.param(
            "東京",
            {"東京": 0, "東京都": 1, "北東京市": 2, "京東": 3, "東北京都": 3},
            ["東京", "北東京市", "東京都"],
            id="Japanese text in names",
        ),
        pytest.param(
            "東京都の人口は",
            {"東京": 1, "人口": 2, "東京都の人口": 0, "京都市": 3, "大阪": 3},
            ["人口", "東京", "東京都の人口"],
            id="names in a Japanese question",
        ),
        pytest.param("東京 大阪", {"大阪東京線": 0, "東京線": 1}, ["大阪東京線"], id="two Japanese words"),
        pytest.param("iPhoneの価格", {"iPhone": 0, "Phone": 1}, ["iPhone"], id="Latin name next to Japanese"),
        pytest.param("スミス", {"ジョン・スミス": 0}, ["ジョン・スミス"], id="Katakana"),
        pytest.param("민국", {"대한민국": 0}, ["대한민국"], id="Hangul"),
        pytest.param("นคร", {"มหานคร": 0}, ["มหานคร"], id="Thai"),
        pytest.param("ຄອນ", {"ນະຄອນ": 0}, ["ນະຄອນ"], id="Lao"),
        pytest.param("គរ", {"នគរ": 0}, ["នគរ"], id="Khmer"),
        pytest.param("နက", {"မနက": 0}, ["မနက"], id="Burmese"),
        # "the" and "of" are common. They are ignored only for names that occur as a whole in a longer query.
        pytest.param(
            "who was the king of the franks",
            {"The": 3, "Of": 3, "Of The": 3, "Franks": 1, "Was The": 2},
            ["Was The", "Franks"],
            id="names of only common words in a question",
        ),
        pytest.param(
            "songs by the beatles", {"The": 2, "The Beatles": 1}, ["The Beatles"], id="a common and another word"
        ),
        pytest.param(
            "THE capital of The north",
            {"the": 1, "THE": 1, "The!": 1, "(Of)": 1, "North": 0},
            ["North"],
            id="common words in any case and with punctuation",
        ),
        pytest.param("the", {"The": 0, "The Beatles": 1, "Of": 2}, ["The", "The Beatles"], id="exactly a common word"),
        pytest.param("of the", {"The": 1, "Of": 2, "Of The": 0}, ["Of The", "Of", "The"], id="only common words"),
        pytest.param("the t", {"The": 0}, ["The"], id="starts of a common word"),
        pytest.param(
            'the songs of "the the"',
            {"The The": 1, "The": 2, "Of": 3},
            ["The", "The The"],
            id="common words in quotes and outside",
        ),
        pytest.param(
            "the laws of france AND the",
            {"The": 2, "Of": 3, "Laws": 1, "France": 0},
            ["The", "Laws", "France"],
            id="common words joined by AND and not",
        ),
    ],
)
def test_names_match_and_are_ordered(store: _Store, url: str, q: str, documents: dict[str, int], expected: list[str]):
    """``documents`` has the number of documents of each stored name."""
    store.common_words()
    for name, count in documents.items():
        store.add(url, name, documents=count)

    body = store.search(url, q)

    assert _names(body) == expected
    assert body["total"] == len(expected)


@pytest.mark.parametrize(
    ("q", "names", "matched_name"),
    [
        pytest.param("merkel", ["Angela Merkel", "Merkel"], "Merkel", id="alias with a better order"),
        pytest.param("angela", ["Angela Merkel", "Angela Kasner"], "Angela Merkel", id="canonical name if equal"),
        pytest.param("kas", ["Angela Merkel", "Ms Kasner", "Angela Kasner"], "Ms Kasner", id="first alias if equal"),
        pytest.param("who is merkel", ["The Chancellor", "Merkel"], "Merkel", id="alias in a question"),
        pytest.param("angela merkel", ["Angela Kasner", "Chancellor Merkel"], None, id="words in different names"),
        pytest.param("merkel", ["Angela Kasner", "?", ""], None, id="aliases without words"),
        pytest.param("the capital of france", ["Touching the Void", "The"], None, id="alias that is a common word"),
        pytest.param("the capital of france", ["Gaul", "The", "France"], "France", id="common word and other alias"),
    ],
)
def test_an_entity_matches_by_its_best_name(store: _Store, q: str, names: list[str], matched_name: str | None):
    """``names`` are the canonical name and the aliases. ``matched_name`` is None if the entity does not match."""
    store.common_words()
    store.entity(*names)

    body = store.search(ENTITIES, q)

    assert [item["matched_name"] for item in body["items"]] == ([matched_name] if matched_name else [])
    assert body["total"] == len(body["items"])


def test_an_entity_is_ordered_by_its_best_name(store: _Store):
    store.entity("Merkel (Angela)", "A. Merkel", "Angela Merkel", "ANGELA MERKEL")
    store.entity("Angela Dorothea Merkel", documents=5)

    body = store.search(ENTITIES, "angela merkel")

    assert [item["id"] for item in body["items"]] == [1, 2]


@both_routes
def test_matches_by_keyword_are_complete_and_need_no_model(store: _Store, url: str):
    store.model.broken = True
    names = [f"Tax {number:03}" for number in range(130)]
    for name in names:
        store.add(url, name)

    body = store.search(url, "tax", cursor=2, limit=100)

    assert body["total"] == 130
    assert _names(body) == names[100:]


@both_routes
def test_a_query_can_have_500_characters(store: _Store, url: str):
    store.add(url, "Angela Merkel")

    q = "xx " + "x " * 242 + "angela merkel"
    assert len(q) == 500
    assert _names(store.search(url, q)) == ["Angela Merkel"]


# ---------------------------------------------------------------------------------------------------------------------
# Matches by meaning
# ---------------------------------------------------------------------------------------------------------------------


@both_routes
@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("keyword", [("Merkel", True), ("Angela Merkel", True), ("Una Merkel", True)]),
        (
            "semantic",
            [("Head of state", False), ("Chancellor", False), ("Una Merkel", False), ("Angela Merkel", False)],
        ),
        # A match by name keeps its place, however close it is.
        (
            None,
            [
                ("Merkel", True),
                ("Angela Merkel", True),
                ("Una Merkel", True),
                ("Head of state", False),
                ("Chancellor", False),
            ],
        ),
    ],
)
def test_each_mode_matches_by_name_or_meaning(
    store: _Store, url: str, mode: str | None, expected: list[tuple[str, bool]]
):
    """``expected`` has the names, and whether they match by name."""
    for name, documents, similarity in [
        ("Chancellor", 9, 0.8),
        ("Head of state", 0, 0.9),
        ("Angela Merkel", 5, 0.7),
        ("Una Merkel", 1, 0.75),
        ("Merkel", 0, 0.0),
        ("Weather", 9, 0.45),
    ]:
        store.add(url, name, documents=documents, embedding=_vector(similarity))

    body = store.search(url, "merkel NOT war", mode)

    assert _names(body) == [name for name, _ in expected]
    assert body["total"] == len(expected)
    if url == ENTITIES:
        assert [item["matched_name"] for item in body["items"]] == [
            name if by_name else None for name, by_name in expected
        ]
    assert store.model.texts == ([] if mode == "keyword" else ["merkel"])


@both_routes
def test_matches_by_meaning_are_the_closest_20(store: _Store, url: str):
    names = [f"Name {number:02}" for number in range(25)]
    names[3], names[22] = "Tax 03", "Tax 22"
    for number, name in reversed(list(enumerate(names))):
        store.add(url, name, embedding=_vector(0.95 - number / 100))

    semantic = store.search(url, "tax", "semantic", limit=100)
    hybrid = store.search(url, "tax", "hybrid", limit=100)

    assert (_names(semantic), semantic["total"]) == (names[:20], 20)
    # "Tax 03" is one of the closest 20, so no other name takes its place.
    assert _names(hybrid) == ["Tax 03", "Tax 22"] + [name for name in names[:20] if name != "Tax 03"]
    assert hybrid["total"] == 21


@both_routes
def test_a_zero_vector_matches_only_by_name(store: _Store, url: str):
    store.add(url, "Tax", embedding=[0.0, 0.0])
    store.add(url, "Levy", embedding=[0.0, 0.0])
    store.add(url, "Duty", embedding=_vector(0.9))

    assert _names(store.search(url, "tax", "semantic")) == ["Duty"]
    assert _names(store.search(url, "tax", "hybrid")) == ["Tax", "Duty"]


@both_routes
def test_a_query_without_words_can_match_by_meaning(store: _Store, url: str):
    store.add(url, "Money", embedding=_vector(0.9))
    store.add(url, "$", embedding=_vector(0))

    assert _names(store.search(url, "$", "hybrid")) == ["Money"]


@pytest.mark.parametrize(("url", "names"), [(ENTITIES, ["Touching the Void", "The"]), (TOPICS, ["The"])])
def test_a_name_of_only_common_words_can_match_by_meaning(store: _Store, url: str, names: list[str]):
    store.common_words()
    store.add(url, *names, documents=9, embedding=_vector(0.7))
    store.add(url, "Paris", embedding=_vector(0.9))
    store.add(url, "France", embedding=_vector(0))

    body = store.search(url, "the capital of france", "hybrid")

    assert _names(body) == ["France", "Paris", names[0]]
    assert body["total"] == 3
    if url == ENTITIES:
        assert [item["matched_name"] for item in body["items"]] == ["France", None, None]


@both_routes
@pytest.mark.parametrize(
    ("q", "mode"),
    [
        pytest.param("the capital of france", "semantic", id="by meaning"),
        pytest.param("the", "keyword", id="one word"),
        pytest.param("the", "hybrid", id="one word, hybrid"),
    ],
)
def test_common_words_are_looked_up_only_if_needed(store: _Store, url: str, q: str, mode: str):
    store.common_words()
    store.add(url, "The", embedding=_vector(0.9))

    assert _names(store.search(url, q, mode)) == ["The"]
    assert not [entry for entry in store.session.log if "text_annotations" in entry]


# ---------------------------------------------------------------------------------------------------------------------
# Topics that share a name
# ---------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
def test_topics_with_the_same_name_are_one_result(store: _Store, mode: str):
    close = _vector(0.9)
    store.topic("Tax", "a1", "a2", "b1", embedding=close)
    store.topic("Tax", "a1", "c1", embedding=close)
    store.topic("tax", "a1", embedding=close)
    store.topic("Tax-", embedding=close)
    store.topic("Weather", "a1", "b1", "c1", "d1")

    body = store.search(TOPICS, "tax", mode)

    counts = [(item["name"], item["document_count"]) for item in body["items"]]
    assert sorted(counts) == [("Tax", 3), ("Tax-", 0), ("tax", 1)]
    assert body["total"] == 3
    if mode == "keyword":
        assert counts == [("Tax", 3), ("tax", 1), ("Tax-", 0)]


def test_a_topic_name_is_as_close_as_its_closest_topic(store: _Store):
    # There are more than 20 topics with the closest name.
    for number in range(30):
        store.topic("Duty", embedding=_vector(0.99 - number / 1_000))
    for similarity in (0.1, 0.95):
        store.topic("Levy", embedding=_vector(similarity))
    # The similarity to a zero vector is NaN, which Postgres sorts above every number.
    store.topic("Toll", embedding=[0.0, 0.0])
    store.topic("Toll", embedding=_vector(0.93))
    others = [f"Name {number:02}" for number in range(20)]
    for number, name in enumerate(others):
        store.topic(name, embedding=_vector(0.9 - number / 100))

    body = store.search(TOPICS, "tax", "semantic", limit=100)

    assert _names(body) == ["Duty", "Levy", "Toll", *others[:17]]


# ---------------------------------------------------------------------------------------------------------------------
# Paging
# ---------------------------------------------------------------------------------------------------------------------


def test_equal_entities_are_ordered_by_name_and_id_on_all_pages(store: _Store):
    # The number of documents orders only matches by name.
    for name, documents, similarity in [("Tax b", 0, 0), ("Levy b", 5, 0.9), ("Tax a", 0, 0), ("Levy a", 0, 0.9)] * 3:
        store.entity(name, documents=documents, embedding=_vector(similarity))

    pages = [store.search(ENTITIES, "tax", "hybrid", cursor=cursor, limit=5) for cursor in (1, 2, 3)]

    ids = [item["id"] for page in pages for item in page["items"]]
    assert ids == [3, 7, 11, 1, 5, 9, 4, 8, 12, 2, 6, 10]
    assert [(page["total"], page["total_pages"]) for page in pages] == [(12, 3)] * 3
    assert [(page["previous_cursor"], page["next_cursor"]) for page in pages] == [(None, 2), (1, 3), (2, None)]


def test_equal_topics_are_ordered_by_name_on_all_pages(store: _Store):
    for letter in "dbfaec":
        store.topic(f"Levy {letter}", embedding=_vector(0.9))
        store.topic(f"Tax {letter}")

    pages = [store.search(TOPICS, "tax", "hybrid", cursor=cursor, limit=5) for cursor in (1, 2, 3, 4)]

    expected = [f"{word} {letter}" for word in ("Tax", "Levy") for letter in "abcdef"]
    assert [_names(page) for page in pages] == [expected[:5], expected[5:10], expected[10:], []]
    assert [page["total"] for page in pages] == [12] * 4


# ---------------------------------------------------------------------------------------------------------------------
# The routes
# ---------------------------------------------------------------------------------------------------------------------

_ONE_PAGE = {"total_pages": 1, "next_cursor": None, "previous_cursor": None}


def test_an_entity_has_every_field(store: _Store):
    store.ontology(7, "Politician", "#ff0000")
    store.entity("Angela Merkel", "Merkel", 'The "Chancellor"', documents=3, ontology=(7, "person.politician"))
    store.entity("Una Merkel", ontology=(None, "person.actor"))

    assert store.search(ENTITIES, "merkel") == _ONE_PAGE | {
        "items": [
            {
                "id": 1,
                "canonical_name": "Angela Merkel",
                "ontology_path": "person.politician",
                "ontology_name": "Politician",
                "color": "#ff0000",
                "aliases": ["Merkel", 'The "Chancellor"'],
                "mention_count": 6,
                "document_count": 3,
                "matched_name": "Merkel",
            },
            {
                "id": 2,
                "canonical_name": "Una Merkel",
                "ontology_path": "person.actor",
                # As in the list of entities, the last part of the path stands in for a missing type.
                "ontology_name": "actor",
                "color": None,
                "aliases": [],
                "mention_count": 0,
                "document_count": 0,
                "matched_name": "Una Merkel",
            },
        ],
        "total": 2,
    }


def test_a_topic_has_every_field(store: _Store):
    store.topic("Tax", "a1", "b1")

    assert store.search(TOPICS, "tax") == _ONE_PAGE | {"items": [{"name": "Tax", "document_count": 2}], "total": 1}


@both_routes
@pytest.mark.parametrize(
    ("parameters", "field"),
    [
        pytest.param({}, "q", id="no q"),
        pytest.param({"q": ""}, "q", id="empty q"),
        pytest.param({"q": " \t"}, "q", id="q of whitespace"),
        pytest.param({"q": "x" * 501}, "q", id="q too long"),
        pytest.param({"q": "tax", "mode": "fuzzy"}, "mode", id="unknown mode"),
        pytest.param({"q": "tax", "cursor": 0}, "cursor", id="cursor 0"),
        pytest.param({"q": "tax", "limit": 101}, "limit", id="limit too large"),
    ],
)
def test_invalid_parameter_is_named(store: _Store, url: str, parameters: dict[str, Any], field: str):
    response = store.get(url, **parameters)

    assert response.status_code == 422
    assert re.search(rf"^query\.{field}\b.*: ", response.json()["detail"]), response.text
    assert store.session.log == []


@both_routes
@pytest.mark.parametrize("mode", ["keyword", "hybrid"])
@pytest.mark.parametrize("q", ['"angela merkel', "tax AND", "NOT tax", "?!"])
def test_syntax_error_is_explained(store: _Store, url: str, mode: str, q: str):
    with pytest.raises(SearchQueryError) as error:
        parse_query(q)

    response = store.get(url, q=q, mode=mode)

    assert response.status_code == 422
    assert response.json()["detail"] == str(error.value)
    assert store.session.log == []
    assert store.model.texts == []


@both_routes
def test_request_without_a_token_is_unauthorized(store: _Store, url: str, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delitem(main_app.dependency_overrides, require_auth)

    response = store.get(url, q="tax")

    assert response.status_code == 401
    assert store.session.log == []
    assert store.model.texts == []


@both_routes
@pytest.mark.parametrize("mode", ["hybrid", "semantic"])
def test_search_by_meaning_without_a_model_is_unavailable(store: _Store, url: str, mode: str):
    store.model.broken = True

    response = store.get(url, q="tax", mode=mode)

    assert response.status_code == 503
    assert response.json()["detail"]
    assert re.search(r"/srv|nli_compressed", response.text) is None, response.text


@both_routes
@pytest.mark.parametrize(
    "statement",
    [
        pytest.param("", id="first statement"),
        pytest.param("&@~", id="lookup of a common word"),
        pytest.param("<=>", id="search"),
    ],
)
def test_a_search_over_the_time_limit_is_unavailable(store: _Store, url: str, statement: str):
    driver_error = Exception("canceling statement due to statement timeout")
    driver_error.sqlstate = "57014"  # type: ignore[attr-defined]
    store.session.failure = (DBAPIError("SELECT secret", {}, driver_error), statement)
    store.common_words()

    response = store.get(url, q="the tax")

    assert response.status_code == 503
    assert "The search took too long" in response.text
    assert re.search(r"SELECT|canceling|57014", response.text) is None, response.text


@both_routes
def test_settings_come_first_and_end_with_the_transaction(store: _Store, url: str):
    store.common_words()
    store.search(url, "the tax", "hybrid")

    log = store.session.log
    first_search = next(index for index, entry in enumerate(log) if isinstance(entry, str))
    settings = [entry for entry in log[:first_search] if isinstance(entry, tuple)]
    assert {("statement_timeout", "10s", True), ("jit", "off", True)} <= set(settings)
    # Only the search for entities uses the vector index.
    if url == ENTITIES:
        assert {("hnsw.ef_search", "100", True), ("hnsw.iterative_scan", "strict_order", True)} <= set(settings)
    # PGroonga finds whole words only in an index scan.
    lookups = [index for index, entry in enumerate(log) if isinstance(entry, str) and "&@~" in entry]
    assert lookups, "No common word was looked up"
    for lookup in lookups:
        assert {entry[0]: entry[1] for entry in log[:lookup] if isinstance(entry, tuple)}.get("enable_seqscan") == "off"
    # The main search, which comes last, may scan sequentially again.
    search = max(index for index, entry in enumerate(log) if isinstance(entry, str))
    assert {entry[0]: entry[1] for entry in log[:search] if isinstance(entry, tuple)}.get("enable_seqscan") != "off"
    # Otherwise the settings would stay on the pooled connection for other requests.
    assert all(entry[2] for entry in log if isinstance(entry, tuple))


@pytest.mark.parametrize(("url", "operation_id"), [(ENTITIES, "searchKBEntities"), (TOPICS, "searchTopics")])
def test_operation_id_names_the_generated_client_function(url: str, operation_id: str):
    assert main_app.openapi()["paths"][url]["get"]["operationId"] == operation_id
