"""Stories 204-sentence-search-api, 220-keyword-matching and 221-common-words-in-sentence-search:
``GET /search/sentences`` and the SQL behind it.

PGroonga and pgvector indexes exist only in Postgres. The tests therefore

* run ``fuse`` on SQLite with fixed hits,
* run ``search_sentences`` and the statements without PGroonga conditions on DuckDB, which understands SQL compiled for
  Postgres, has the ``<=>`` operator, and sorts NaN above every number as Postgres does,
* check the PGroonga conditions, which run nowhere here, on the statement compiled for Postgres,
* call the route in the real app with a fake repository and a fake embedding model.
"""

import asyncio
import math
import re
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, Literal
from unittest.mock import MagicMock

import duckdb
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Column, Float, MetaData, String, Table, create_engine, func, insert, select
from sqlalchemy.dialects.postgresql import asyncpg
from sqlalchemy.engine.result import IteratorResult, SimpleResultMetaData
from sqlalchemy.exc import DBAPIError

from lang3s.core import config
from lang3s.services.apps.main import app as main_app
from lang3s.services.common.exceptions import ServiceUnavailableException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.common.text_models import TextAnnotationModel
from lang3s.services.domain.search.query import SearchQuery, SearchQueryError, parse_query
from lang3s.services.domain.search.repository import SearchRepository, fuse
from lang3s.services.domain.search.router import get_search_repository
from lang3s.services.domain.search.schemas import SentenceSearchItem, TextRange

type Mode = Literal["hybrid", "keyword", "semantic"]
type Hits = list[tuple[str, float]]

DIMENSION = config.semantic_embedding_dimension

# The hits that stand in for the two result lists.
_metadata = MetaData()
KEYWORD_HITS = Table("keyword_hits", _metadata, Column("id", String), Column("score", Float))
SEMANTIC_HITS = Table("semantic_hits", _metadata, Column("id", String), Column("score", Float))


def _hits(table: Table) -> Any:
    return select(table.c.id, table.c.score)


def _vector(similarity: float) -> list[float]:
    """A unit vector with this cosine similarity to ``_vector(1)``."""
    return [similarity, math.sqrt(1 - similarity**2)] + [0.0] * (DIMENSION - 2)


def _compile(statement: Any) -> tuple[str, list[Any]]:
    """The SQL as sent to Postgres, and its bound values in order."""
    compiled = statement.compile(dialect=asyncpg.dialect(), compile_kwargs={"render_postcompile": True})
    values = [compiled.params[name] for name in compiled.positiontup or []]
    return str(compiled), [list(value) if isinstance(value, tuple) else value for value in values]


# ---------------------------------------------------------------------------------------------------------------------
# Reciprocal rank fusion (criteria 4 and 5)
# ---------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("keyword", "semantic", "ranks"),
    [
        pytest.param(
            [("b", 9.0), ("a", 12.5), ("c", 1.0)],
            [("d", 0.6), ("c", 0.7), ("a", 0.9)],
            {"a": (1, 1), "b": (2, None), "c": (3, 2), "d": (None, 3)},
            id="ranked by score",
        ),
        pytest.param(
            [("c", 2.0), ("a", 2.0), ("b", 2.0)],
            [("b", 0.5), ("d", 0.5)],
            {"a": (1, None), "b": (2, 1), "c": (3, None), "d": (None, 2)},
            id="equal scores ranked by id",
        ),
        pytest.param([("a", 1.0)], [], {"a": (1, None)}, id="keyword only"),
        pytest.param([], [("a", 0.9)], {"a": (None, 1)}, id="semantic only"),
        pytest.param([], [], {}, id="no hits"),
    ],
)
def test_fuse_returns_each_sentence_once_with_its_rrf_score(
    keyword: Hits, semantic: Hits, ranks: dict[str, tuple[int | None, int | None]]
):
    engine = create_engine("sqlite://")
    with engine.connect() as connection:
        _metadata.create_all(connection)
        for table, hits in ((KEYWORD_HITS, keyword), (SEMANTIC_HITS, semantic)):
            for sentence_id, score in hits:
                connection.execute(insert(table).values(id=sentence_id, score=score))
        # Like the real semantic statement, this input has its own order and limit.
        nearest = _hits(SEMANTIC_HITS).order_by(SEMANTIC_HITS.c.score.desc()).limit(200)
        fused = fuse(_hits(KEYWORD_HITS), nearest).subquery()
        rows = connection.execute(
            select(fused.c.id, fused.c.score, fused.c.keyword_match, fused.c.semantic_match).order_by(fused.c.id)
        ).all()
    engine.dispose()

    assert [row.id for row in rows] == sorted(ranks)
    for row in rows:
        keyword_rank, semantic_rank = ranks[row.id]
        assert row.score == pytest.approx(sum(1 / (60 + rank) for rank in ranks[row.id] if rank))
        assert (bool(row.keyword_match), bool(row.semantic_match)) == (
            keyword_rank is not None,
            semantic_rank is not None,
        )


# ---------------------------------------------------------------------------------------------------------------------
# The repository
# ---------------------------------------------------------------------------------------------------------------------


def _match_positions(content: str, terms: list[str]) -> list[list[int]]:
    """``pgroonga_match_positions_character``: the [offset, length] of each match, in characters.

    Like the real function, it never finds a term that contains whitespace, and it finds a term inside a longer word,
    which the index does not.
    """
    words = [term for term in terms if not re.search(r"\s", term)]
    matches = (match for word in words for match in re.finditer(re.escape(word), content, re.IGNORECASE))
    return sorted([match.start(), len(match.group())] for match in matches)


def _keyword_score(content: str, query: str) -> int:
    """How many terms of a PGroonga query without NOT are whole words of ``content``, or 0 if it does not match."""
    found = {term: bool(re.search(rf"\b{re.escape(term)}\b", content, re.I)) for term in re.findall('"(.+?)"', query)}
    # A space means AND, which binds tighter than OR, like "&" and "|".
    expression = re.sub('"(.+?)"', lambda term: str(found[term[1]]), query).replace(" OR ", "|").replace(" ", "&")
    return sum(found.values()) if eval(expression) else 0


class _Session:
    """The ``AsyncSession`` query methods, run on DuckDB.

    ``log`` holds the settings, as (name, value, transaction only), and the SQL of the other statements, in order.
    A statement with a ``pgroonga_condition`` cannot run, so it is logged and finds no rows.
    ``failure`` is an error to raise, and a part of the SQL of the statement that raises it.
    """

    def __init__(self, connection: duckdb.DuckDBPyConnection):
        self.connection = connection
        self.log: list[tuple[str, str, bool] | str] = []
        self.failure: tuple[DBAPIError, str] | None = None
        connection.create_function("set_config", self._set_config, ["VARCHAR", "VARCHAR", "BOOLEAN"], "VARCHAR")  # type: ignore[arg-type]
        connection.create_function("keyword_score", _keyword_score, ["VARCHAR", "VARCHAR"], "INTEGER")  # type: ignore[arg-type]

    def _set_config(self, name: str, value: str, is_local: bool) -> str:
        self.log.append((name, value, is_local))
        return value

    def _run(self, statement: Any) -> Any:
        sql, values = _compile(statement)
        if "set_config" not in sql:
            self.log.append(sql)
            if self.failure is not None and self.failure[1] in sql:
                raise self.failure[0]
        if "pgroonga_condition" in sql:
            count = {"scalar.return_value": 3, "scalar_one.return_value": 3, "scalar_one_or_none.return_value": 3}
            return MagicMock(**count, **{"all.return_value": [], "fetchall.return_value": []})
        sql = re.sub(r"HALFVEC\((\d+)\)", r"FLOAT[\1]", sql).replace("JSONB", "JSON")
        sql = re.sub(r"(\S+) &@~ (CAST\([^()]*\))", r"keyword_score(\1, \2) > 0", sql)
        cursor = self.connection.execute(sql, values)
        names = [column[0] for column in cursor.description or []]
        return IteratorResult(SimpleResultMetaData(names), iter(cursor.fetchall()))

    async def execute(self, statement: Any) -> Any:
        return self._run(statement)

    async def scalar(self, statement: Any) -> Any:
        return self._run(statement).scalar()

    async def scalars(self, statement: Any) -> Any:
        return self._run(statement).scalars()


class _FixedHitsRepository(SearchRepository):
    """The real repository, but the two result lists are the rows of the hit tables."""

    def keyword_statement(self, query: SearchQuery) -> Any:
        return _hits(KEYWORD_HITS)

    def semantic_statement(self, query: SearchQuery, embedding: Any, min_similarity: float) -> Any:
        return _hits(SEMANTIC_HITS)


class _MatchingRepository(_FixedHitsRepository):
    """The keyword hits are those rows of the hit table that match the query, scored by how many terms they have."""

    def keyword_statement(self, query: SearchQuery) -> Any:
        score = func.keyword_score(TextAnnotationModel.content, query.pgroonga)
        has_same_id = TextAnnotationModel.id == KEYWORD_HITS.c.id
        return select(KEYWORD_HITS.c.id, score.label("score")).join(TextAnnotationModel, has_same_id).where(score > 0)


class _Corpus:
    def __init__(self, connection: duckdb.DuckDBPyConnection):
        self.connection = connection
        self.session: Any = _Session(connection)
        self.fixed_hits_repository: type[SearchRepository] = _FixedHitsRepository

    def add(
        self,
        sentence_id: str,
        content: str = "text",
        *,
        keyword: float | None = None,
        semantic: float | None = None,
        embedding: list[float] | None = None,
        type_: str = "sentence",
        is_stopword: bool = False,
    ) -> None:
        """Store an annotation of its own document. ``keyword`` and ``semantic`` are its scores in the fixed hits."""
        self.connection.execute(
            "INSERT INTO documents VALUES ($1, $2, NULL)", [f"doc-{sentence_id}", f"Title {sentence_id}"]
        )
        self.connection.execute(
            "INSERT INTO text_annotations VALUES ($1, $2, $3, $4, $5, $6)",
            [sentence_id, f"doc-{sentence_id}", type_, content, is_stopword, embedding or _vector(1)],
        )
        if keyword is not None:
            self.connection.execute("INSERT INTO keyword_hits VALUES ($1, $2)", [sentence_id, keyword])
        if semantic is not None:
            self.connection.execute("INSERT INTO semantic_hits VALUES ($1, $2)", [sentence_id, semantic])

    def search(
        self, q: str, mode: Mode, *, offset: int = 0, limit: int = 25, fixed_hits: bool = True
    ) -> tuple[list[SentenceSearchItem], int]:
        repository = (self.fixed_hits_repository if fixed_hits else SearchRepository)(self.session)
        return asyncio.run(
            repository.search_sentences(
                query=parse_query(q),
                mode=mode,
                embedding=None if mode == "keyword" else _vector(1),
                min_similarity=0.35,
                offset=offset,
                limit=limit,
            )
        )


@pytest.fixture
def corpus() -> Iterator[_Corpus]:
    with duckdb.connect() as connection:
        connection.execute("CREATE TABLE documents (id VARCHAR, title VARCHAR, metadata JSON)")
        connection.execute(
            "CREATE TABLE text_annotations (id VARCHAR, document_id VARCHAR, type VARCHAR, content VARCHAR, "
            f"is_stopword BOOLEAN, embedding FLOAT[{DIMENSION}])"
        )
        connection.execute("CREATE TABLE keyword_hits (id VARCHAR, score DOUBLE)")
        connection.execute("CREATE TABLE semantic_hits (id VARCHAR, score DOUBLE)")
        connection.create_function(
            "pgroonga_match_positions_character",
            _match_positions,
            ["VARCHAR", "VARCHAR[]"],  # type: ignore[arg-type]
            "INTEGER[][]",  # type: ignore[arg-type]
        )
        yield _Corpus(connection)


@pytest.fixture
def common_corpus(corpus: _Corpus) -> _Corpus:
    """A corpus in which "the" and "of" are common, and three sentences that a search can find."""
    corpus.connection.execute("""INSERT INTO documents VALUES ('common', 'Common', '{"language": "en"}')""")
    corpus.connection.execute(
        "INSERT INTO text_annotations SELECT 'common-' || i, 'common', 'sentence', "
        "CASE WHEN i < 200 THEN 'the of' ELSE 'weather' END, false, NULL FROM range(1000) AS numbers(i)"
    )
    corpus.fixed_hits_repository = _MatchingRepository
    corpus.add("a-tax", "A tax", keyword=1)
    corpus.add("b-both", "The tax of France", keyword=1)
    corpus.add("c-the", "The levy", keyword=1, semantic=0.9)
    return corpus


def _summary(items: list[SentenceSearchItem]) -> list[tuple[str, set[str], list[str]]]:
    """Each item's id, the lists it was in, and the text its ranges cover."""
    return [
        (item.id, set(item.matched_by), [item.text[range_.start : range_.end] for range_ in item.ranges])
        for item in items
    ]


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (
            "hybrid",
            [
                ("d-both", {"keyword", "semantic"}, ["Tax", "tax", "首相"]),
                # Both are second in their list, so the id decides.
                ("a-meaning", {"semantic"}, []),
                ("b-keyword", {"keyword"}, ["首相"]),
            ],
        ),
        ("keyword", [("d-both", {"keyword"}, ["Tax", "tax", "首相"]), ("b-keyword", {"keyword"}, ["首相"])]),
        ("semantic", [("d-both", {"semantic"}, []), ("a-meaning", {"semantic"}, [])]),
    ],
)
def test_items_are_ranked_and_say_how_and_where_they_matched(
    corpus: _Corpus, mode: Mode, expected: list[tuple[str, set[str], list[str]]]
):
    # This one contains a search term, but it was found only by meaning.
    corpus.add("a-meaning", "A tax by another name", semantic=0.7)
    corpus.add("b-keyword", "首相", keyword=3.5)
    corpus.add("c-no-match", "Weather")
    # The emoji is one character, but two UTF-16 units.
    corpus.add("d-both", "\U0001f600 Tax and tax for 首相", keyword=8.25, semantic=0.9)

    items, total = corpus.search("tax OR 首相", mode)

    assert _summary(items) == expected
    assert total == len(expected)
    first = items[0]
    assert (first.document_id, first.document_title) == ("doc-d-both", "Title d-both")
    assert first.text == "\U0001f600 Tax and tax for 首相"
    # RRF for hybrid, otherwise the score of the list itself.
    assert first.score == pytest.approx({"hybrid": 2 / 61, "keyword": 8.25, "semantic": 0.9}[mode])


@pytest.mark.parametrize(
    ("q", "marked"),
    [
        # Phrases, in any case and with any whitespace.
        pytest.param('"prime minister"', "the [prime minister] spoke", id="same spelling"),
        pytest.param('"prime minister"', "the [Prime Minister] spoke", id="other case"),
        pytest.param('"prime minister"', "the [prime  minister] spoke", id="two spaces"),
        pytest.param('"prime minister"', "the [prime\nminister] spoke", id="line break"),
        pytest.param('"prime minister"', "the [primeminister] spoke", id="no space"),
        pytest.param(
            '"prime minister"',
            "two prime ministers, a subprime minister and a [prime minister]",
            id="phrase that ends inside a word",
        ),
        pytest.param('"10 percent"', "110 percent or [10 percent]", id="phrase that starts inside a number"),
        pytest.param(
            '"prime minister"', "prime, minister or prime-minister, but [prime minister]", id="punctuation between"
        ),
        pytest.param('spoke "prime minister"', "a [prime minister] [spoke] to a [prime minister]", id="sorted"),
        pytest.param('"10.3% (net) rise"', "a [10.3% (net) rise], not a 1003% (net) rise", id="literal characters"),
        pytest.param('"prime minister" OR minister', "a [prime minister] and a [minister]", id="word inside phrase"),
        pytest.param('"prime minister" OR "minister spoke"', "the [prime minister spoke]", id="overlapping phrases"),
        pytest.param('"prime minister"', "\U0001f600 a [prime minister] \U0001f600 [prime minister]", id="emoji"),
        # Only whole words match. The index never splits a run of letters, or of digits.
        pytest.param("art", "[Art]: a party, an artist and a smart [art]'s start", id="letters around a word"),
        pytest.param("art policy", "the party [policy]", id="only inside another word"),
        pytest.param("caf", "a café or a [caf]", id="accented letter"),
        pytest.param("cafe", "cafe\u0301 or [cafe]", id="letter with a combining accent"),
        pytest.param("мир", "мировой [мир]", id="Cyrillic"),
        pytest.param("19", "COVID[19] and COVID-[19], not 2019 or 190", id="digits"),
        pytest.param("COVID", "[COVID]19 and [COVID]-19", id="letters next to digits"),
        pytest.param("C++", "[C++], [C++]20", id="symbols"),
        # The index splits Japanese and Korean into pairs, so a word is found inside a longer run.
        pytest.param("首相", "日本の[首相]が[首相]官邸で", id="Japanese"),
        pytest.param("京都", "[京都]から東[京都]へ", id="kanji inside a word"),
        pytest.param("サッカー", "女子[サッカー]部", id="katakana next to kanji"),
        pytest.param("한국", "[한국]어를 배우는 [한국] 학생", id="Korean"),
        pytest.param("AI", "生成[AI]技術はFAIRではない", id="Latin letters next to Japanese"),
    ],
)
def test_ranges_cover_whole_words_and_phrases_and_never_overlap(corpus: _Corpus, q: str, marked: str):
    """``marked`` is the sentence with its expected ranges in square brackets."""
    corpus.add("a", re.sub(r"[\[\]]", "", marked), keyword=1)

    [item], _ = corpus.search(q, "keyword")

    # Offsets into the sentence, which has none of the brackets.
    expected = [
        (match.start() - 2 * index, match.end() - 2 * (index + 1))
        for index, match in enumerate(re.finditer(r"\[.*?\]", marked, re.DOTALL))
    ]
    assert [(range_.start, range_.end) for range_ in item.ranges] == expected


@pytest.mark.parametrize("mode", ["hybrid", "keyword", "semantic"])
def test_pages_of_equal_scores_neither_repeat_nor_skip_a_sentence(corpus: _Corpus, mode: Mode):
    ids = [f"s{number:02}" for number in range(12)]
    for number in (7, 2, 11, 0, 5, 9, 4, 1, 10, 3, 8, 6):
        # In hybrid mode every even sentence has the same RRF score as the odd one after it.
        in_keyword = mode == "keyword" or (mode == "hybrid" and number % 2 == 0)
        corpus.add(ids[number], **{"keyword" if in_keyword else "semantic": 0.5})

    pages = [corpus.search("text", mode, offset=offset, limit=5) for offset in (0, 5, 10)]

    assert [[item.id for item in items] for items, _ in pages] == [ids[:5], ids[5:10], ids[10:]]
    assert [total for _, total in pages] == [12, 12, 12]


@pytest.mark.parametrize("mode", ["hybrid", "keyword", "semantic"])
def test_no_hits_are_an_empty_page(corpus: _Corpus, mode: Mode):
    corpus.add("a", "Weather")

    assert corpus.search("tax", mode) == ([], 0)


@pytest.mark.parametrize("mode", ["hybrid", "keyword"])
@pytest.mark.parametrize(
    ("q", "by_keyword"),
    [
        ("the tax", {"a-tax": ["tax"], "b-both": ["tax"]}),
        # Words in quotes or joined by AND are never common.
        ('"the" tax', {"a-tax": ["tax"], "b-both": ["The", "tax"], "c-the": ["The"]}),
        ("the AND tax of", {"b-both": ["The", "tax"]}),
        # If all words are common, all are used.
        ("the of", {"b-both": ["The", "of"], "c-the": ["The"]}),
    ],
)
def test_ignored_common_words_neither_match_nor_are_marked(
    common_corpus: _Corpus, mode: Mode, q: str, by_keyword: dict[str, list[str]]
):
    """``by_keyword`` has the text that the ranges cover in each sentence that matches by keyword."""
    items, total = common_corpus.search(q, mode)

    found = {id_: marked for id_, matched_by, marked in _summary(items) if "keyword" in matched_by}
    assert found == by_keyword
    by_meaning = {id_: marked for id_, matched_by, marked in _summary(items) if "keyword" not in matched_by}
    assert by_meaning == ({"c-the": []} if mode == "hybrid" and "c-the" not in by_keyword else {})
    assert total == len(items)


def test_ignored_common_words_count_towards_the_rank(common_corpus: _Corpus):
    items, _ = common_corpus.search("the tax", "keyword")

    # Without "the", both would have the same score, and the id would decide.
    assert [item.id for item in items] == ["b-both", "a-tax"]


def test_a_search_by_meaning_does_not_look_up_common_words(common_corpus: _Corpus):
    items, total = common_corpus.search("the tax", "semantic")

    assert (_summary(items), total) == ([("c-the", {"semantic"}, [])], 1)
    assert not [entry for entry in common_corpus.session.log if "&@~" in entry or "metadata" in entry]


def _semantic_hits(corpus: _Corpus, min_similarity: float) -> dict[str, float]:
    statement = SearchRepository(corpus.session).semantic_statement(parse_query("tax"), _vector(1), min_similarity)
    rows = asyncio.run(corpus.session.execute(statement)).all()
    scores = {row.id: row.score for row in rows}
    assert len(scores) == len(rows)
    return scores


def test_semantic_hits_are_similar_sentences_with_more_than_stopwords(corpus: _Corpus):
    corpus.add("same", embedding=_vector(1))
    corpus.add("similar", embedding=_vector(0.6))
    corpus.add("too-different", embedding=_vector(0.4))
    corpus.add("opposite", embedding=_vector(-1))
    corpus.add("stopwords", is_stopword=True)
    corpus.add("entity", type_="PERSON")
    # Its similarity is NaN, which Postgres sorts above every number.
    corpus.add("zero-vector", embedding=[0.0] * DIMENSION)

    assert _semantic_hits(corpus, 0.5) == pytest.approx({"same": 1.0, "similar": 0.6}, abs=1e-6)


def test_semantic_hits_are_the_nearest_200(corpus: _Corpus):
    for number in reversed(range(203)):
        corpus.add(f"s{number:03}", embedding=_vector(1 - number / 1000))

    assert sorted(_semantic_hits(corpus, 0.35)) == [f"s{number:03}" for number in range(200)]


def test_semantic_statement_leaves_out_sentences_with_an_excluded_term():
    repository = SearchRepository(MagicMock())
    query = parse_query('minister NOT "tax cut" NOT war')

    sql, values = _compile(repository.semantic_statement(query, _vector(1), 0.35))

    # Applied to each sentence without the index, the condition would use other rules and find "war" in "toward".
    # A plain subquery would look the term up again for every partition of the table. A materialized CTE does it once.
    assert sql.count("&@~") == 1, sql
    lookup = re.search(
        r"\b(\w+) AS MATERIALIZED\s*\(SELECT \S*\bid(?: AS \w+)?\s+FROM text_annotations\b[^()]*"
        r"WHERE [^&]*\bcontent &@~",
        sql,
    )
    assert lookup, sql
    assert re.search(rf"\btext_annotations\.id NOT IN \(SELECT {lookup[1]}\.id\s+FROM {lookup[1]}\)", sql), sql
    assert '"tax cut" OR "war"' in values
    assert "tax cut" not in sql


def test_keyword_statement_ranks_matching_sentences_by_tf_idf():
    repository = SearchRepository(MagicMock())
    query = parse_query("minister (tax OR budget) NOT war")

    sql, values = _compile(repository.keyword_statement(query))

    assert "&@~" in sql
    # The query is one bound value, so no part of it can become SQL.
    assert query.pgroonga in values
    assert "minister" not in sql
    assert "pgroonga_score(" in sql
    # PGroonga's default score only counts occurrences. The scorer may be bound or part of the SQL.
    assert "scorer_tf_idf($index)" in f"{sql} {values}"
    assert "sentence" in values or "'sentence'" in sql
    assert re.search(r"is_stopword (IS|=) false", sql, re.IGNORECASE), sql


@pytest.mark.parametrize(
    ("q", "mode", "settings_before"),
    [
        # A sequential scan would return an error or no score for the keyword condition.
        ("tax", "keyword", {"&@~": {("enable_seqscan", "off")}}),
        ("tax", "semantic", {"<=>": {("hnsw.ef_search", "200"), ("hnsw.iterative_scan", "strict_order")}}),
        # An excluded term has to be looked up in the index too.
        (
            "tax NOT war",
            "semantic",
            {
                "&@~": {("enable_seqscan", "off")},
                "<=>": {("hnsw.ef_search", "200"), ("hnsw.iterative_scan", "strict_order")},
            },
        ),
        (
            "tax",
            "hybrid",
            {
                "&@~": {("enable_seqscan", "off")},
                "<=>": {("hnsw.ef_search", "200"), ("hnsw.iterative_scan", "strict_order")},
            },
        ),
    ],
)
def test_settings_come_first_and_end_with_the_transaction(
    corpus: _Corpus, q: str, mode: Mode, settings_before: dict[str, set[tuple[str, str]]]
):
    corpus.search(q, mode, fixed_hits=False)

    log = corpus.session.log
    for operator, settings in settings_before.items():
        first_use = next(index for index, entry in enumerate(log) if isinstance(entry, str) and operator in entry)
        assert settings <= {entry[:2] for entry in log[:first_use] if isinstance(entry, tuple)}
    first_search = next(index for index, entry in enumerate(log) if isinstance(entry, str))
    before_search = {entry[:2] for entry in log[:first_search] if isinstance(entry, tuple)}
    assert before_search & {("statement_timeout", "10s"), ("statement_timeout", "10000")}
    # Otherwise the settings would stay on the pooled connection for other requests.
    assert all(entry[2] for entry in log if isinstance(entry, tuple))


def _database_error(sqlstate: str | None) -> DBAPIError:
    driver_error = Exception("canceling statement due to statement timeout")
    if sqlstate is not None:
        driver_error.sqlstate = sqlstate  # type: ignore[attr-defined]
    return DBAPIError("SELECT content FROM text_annotations", {}, driver_error)


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param("", id="first statement"),
        pytest.param("&@~", id="lookup of a common word"),
        pytest.param("keyword_hits", id="total"),
        pytest.param("pgroonga_match_positions_character", id="page"),
    ],
)
def test_search_over_the_time_limit_is_a_generic_503(common_corpus: _Corpus, statement: str):
    common_corpus.session.failure = (_database_error("57014"), statement)

    with pytest.raises(ServiceUnavailableException) as raised:
        common_corpus.search("tax", "hybrid")

    message = f"{raised.value} {raised.value.reason}"
    assert re.search(r"SELECT|text_annotations|canceling|57014", message) is None, message


# A driver error without an SQLSTATE is, for example, a lost connection.
@pytest.mark.parametrize("sqlstate", ["42P01", None])
def test_other_database_errors_pass_through(corpus: _Corpus, sqlstate: str | None):
    error = _database_error(sqlstate)
    corpus.session.failure = (error, "")

    with pytest.raises(DBAPIError) as raised:
        corpus.search("tax", "hybrid")

    assert raised.value is error


# ---------------------------------------------------------------------------------------------------------------------
# The route
# ---------------------------------------------------------------------------------------------------------------------

URL = "/search/sentences"


class _FakeRepository:
    def __init__(self) -> None:
        self.items: list[SentenceSearchItem] = []
        self.total = 0
        self.calls: list[dict[str, Any]] = []

    async def search_sentences(
        self,
        query: SearchQuery,
        mode: Mode,
        embedding: list[float] | None,
        min_similarity: float,
        offset: int,
        limit: int,
    ) -> tuple[list[SentenceSearchItem], int]:
        self.calls.append(
            {
                "query": query,
                "mode": mode,
                "embedding": embedding,
                "min_similarity": min_similarity,
                "offset": offset,
                "limit": limit,
            }
        )
        return self.items, self.total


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
        return SimpleNamespace(sentence_embeddings=[[0.25, 0.5] for _ in texts])


@pytest.fixture
def repository(monkeypatch: pytest.MonkeyPatch) -> _FakeRepository:
    repository = _FakeRepository()
    monkeypatch.setitem(main_app.dependency_overrides, get_search_repository, lambda: repository)
    return repository


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> _FakeModel:
    model = _FakeModel()
    monkeypatch.setattr("lang3s.nlp.embedding.Embedder", model)
    return model


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, repository: _FakeRepository, model: _FakeModel) -> TestClient:
    """A client of the real app, signed in as a user without any permission."""
    user = AuthedUser(user_id="user-1", role="user", permissions={})
    monkeypatch.setitem(main_app.dependency_overrides, require_auth, lambda: user)
    # Without a ``with`` block the app's lifespan, which needs a database, does not run.
    return TestClient(main_app, raise_server_exceptions=False)


def test_hybrid_is_the_default_and_embeds_only_the_wanted_words(
    client: TestClient, repository: _FakeRepository, model: _FakeModel, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(config, "search_min_similarity", 0.62)
    q = 'minister AND "tax cut" NOT war'

    assert client.get(URL, params={"q": q}).status_code == 200

    assert model.texts == ["minister tax cut"]
    assert repository.calls == [
        {
            "query": parse_query(q),
            "mode": "hybrid",
            "embedding": [0.25, 0.5],
            "min_similarity": 0.62,
            "offset": 0,
            "limit": 25,
        }
    ]


def test_response_has_every_field_of_an_item(client: TestClient, repository: _FakeRepository):
    repository.items = [
        SentenceSearchItem(
            id="s1",
            document_id="d1",
            document_title="Budget",
            text="Tax <b>cut</b>",
            score=0.03,
            matched_by=["keyword", "semantic"],
            ranges=[TextRange(start=0, end=3)],
        ),
        SentenceSearchItem(
            id="s2", document_id="d2", document_title="", text="Levy", score=0.01, matched_by=["semantic"], ranges=[]
        ),
    ]
    repository.total = 2

    response = client.get(URL, params={"q": "tax"})

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "id": "s1",
                "document_id": "d1",
                "document_title": "Budget",
                "text": "Tax <b>cut</b>",
                "score": 0.03,
                "matched_by": ["keyword", "semantic"],
                "ranges": [{"start": 0, "end": 3}],
            },
            {
                "id": "s2",
                "document_id": "d2",
                "document_title": "",
                "text": "Levy",
                "score": 0.01,
                "matched_by": ["semantic"],
                "ranges": [],
            },
        ],
        "total": 2,
        "total_pages": 1,
        "next_cursor": None,
        "previous_cursor": None,
    }


@pytest.mark.parametrize(
    ("cursor", "total", "offset", "page"),
    [
        (1, 12, 0, {"total": 12, "total_pages": 3, "next_cursor": 2, "previous_cursor": None}),
        (2, 12, 5, {"total": 12, "total_pages": 3, "next_cursor": 3, "previous_cursor": 1}),
        (3, 12, 10, {"total": 12, "total_pages": 3, "next_cursor": None, "previous_cursor": 2}),
        (2, 10, 5, {"total": 10, "total_pages": 2, "next_cursor": None, "previous_cursor": 1}),
        # Past the last page, the way back leads to the last page.
        (9, 12, 40, {"total": 12, "total_pages": 3, "next_cursor": None, "previous_cursor": 3}),
        (1, 0, 0, {"total": 0, "total_pages": 0, "next_cursor": None, "previous_cursor": None}),
    ],
)
def test_paging(
    client: TestClient, repository: _FakeRepository, cursor: int, total: int, offset: int, page: dict[str, int | None]
):
    repository.items = [
        SentenceSearchItem(
            id=f"s{number}", document_id="d", document_title="", text="", score=1, matched_by=["keyword"], ranges=[]
        )
        for number in range(offset, min(offset + 5, total))
    ]
    repository.total = total

    response = client.get(URL, params={"q": "tax", "mode": "keyword", "cursor": cursor, "limit": 5})

    assert response.status_code == 200
    body = response.json()
    assert len(body.pop("items")) == len(repository.items)
    assert body == page
    assert (repository.calls[0]["offset"], repository.calls[0]["limit"]) == (offset, 5)


@pytest.mark.parametrize("mode", ["hybrid", "semantic"])
def test_search_by_meaning_without_a_model_is_unavailable(
    client: TestClient, repository: _FakeRepository, model: _FakeModel, mode: str
):
    model.broken = True

    response = client.get(URL, params={"q": "tax", "mode": mode})

    assert response.status_code == 503
    assert response.json()["code"] == 503
    assert response.json()["detail"]
    assert "/srv" not in response.text
    assert "nli_compressed" not in response.text
    assert repository.calls == []


def test_keyword_search_does_not_need_the_model(client: TestClient, repository: _FakeRepository, model: _FakeModel):
    model.broken = True

    assert client.get(URL, params={"q": "tax", "mode": "keyword"}).status_code == 200
    assert [(call["mode"], call["embedding"]) for call in repository.calls] == [("keyword", None)]


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({}, "q"),
        ({"q": ""}, "q"),
        ({"q": " \t\n"}, "q"),
        ({"q": "x" * 501}, "q"),
        ({"q": "tax", "mode": "fuzzy"}, "mode"),
        ({"q": "tax", "cursor": 0}, "cursor"),
        ({"q": "tax", "limit": 101}, "limit"),
    ],
)
def test_invalid_parameter_is_named(
    client: TestClient, repository: _FakeRepository, model: _FakeModel, params: dict[str, Any], field: str
):
    response = client.get(URL, params=params)

    assert response.status_code == 422
    assert f"query.{field}: " in response.json()["detail"]
    assert repository.calls == []
    assert model.texts == []


def test_query_of_500_characters_is_accepted(client: TestClient, repository: _FakeRepository):
    assert client.get(URL, params={"q": "首" * 500}).status_code == 200
    assert repository.calls[0]["query"].highlight_terms == ("首" * 500,)


@pytest.mark.parametrize("mode", ["hybrid", "keyword", "semantic"])
@pytest.mark.parametrize("q", ['"prime minister', "tax AND", "NOT tax"])
def test_syntax_error_is_explained_to_the_client(
    client: TestClient, repository: _FakeRepository, model: _FakeModel, q: str, mode: str
):
    with pytest.raises(SearchQueryError) as error:
        parse_query(q)

    response = client.get(URL, params={"q": q, "mode": mode})

    assert response.status_code == 422
    assert response.json()["detail"] == str(error.value)
    assert repository.calls == []
    assert model.texts == []


def test_request_without_a_token_is_unauthorized(repository: _FakeRepository, model: _FakeModel):
    response = TestClient(main_app, raise_server_exceptions=False).get(URL, params={"q": "tax"})

    assert response.status_code == 401
    assert repository.calls == []
    assert model.texts == []


def test_operation_id_names_the_generated_client_function():
    assert main_app.openapi()["paths"][URL]["get"]["operationId"] == "searchSentences"
