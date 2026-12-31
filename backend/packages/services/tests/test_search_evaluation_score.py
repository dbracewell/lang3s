"""Story 205-search-relevance-check: scoring search on a sample in a temporary database (criteria 2 to 6).

``Engine.connect`` is replaced by a fake server that records every connection and statement, so no Postgres is needed.
``score`` runs with the real ``parse_query``, ``short_question`` and ``temporary_database``. Replaced are the embedding
model, ``SearchRepository.search_sentences``, ``store_passages`` and ``use_tokenizer``.
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, create_mock_engine, make_url
from sqlalchemy.exc import OperationalError

from lang3s.core import config
from lang3s.services.common.exceptions import ServiceUnavailableException
from lang3s.services.domain.search.query import SearchQuery, parse_query
from lang3s.services.domain.search.repository import SearchRepository
from lang3s.services.domain.search.schemas import SentenceSearchItem
from lang3s.services.evaluation import score as score_module
from lang3s.services.evaluation.__main__ import main
from lang3s.services.evaluation.database import EvaluationError, temporary_database, use_tokenizer
from lang3s.services.evaluation.score import score

PASSWORD = "s3cret/pa55"
SERVER_URL = "postgresql://admin:s3cret%2Fpa55@db.invalid:6543/live"
TEMPORARY = re.compile(r"lang3s_search_check_[0-9a-f]+")

CURRENT, BIGRAM, MECAB = "TokenBigramSplitSymbolAlphaDigit", "TokenBigram", "TokenMecab"
TOKENIZERS = (CURRENT, BIGRAM, MECAB)


class FakeDriverError(Exception):
    """An error of the driver. ``diag`` has the message of the server, or None if the server sent none."""

    def __init__(self, server_message: str | None) -> None:
        super().__init__(f"cannot use {SERVER_URL} with password {PASSWORD}: {server_message}")
        self.diag = SimpleNamespace(message_primary=server_message)


class FakeServer:
    """A Postgres server that holds the names of the databases created on it."""

    def __init__(self) -> None:
        self.connected: list[Any] = []
        self.created: list[str] = []
        self.dropped: list[str] = []
        self.most_at_once = 0
        self.fails_on: str | None = None
        self.message: str | None = None

    def connect(self, engine: Engine) -> MagicMock:
        self.connected.append(engine)
        connection = MagicMock(name="Connection", engine=engine)
        connection.__enter__.return_value = connection
        connection.__exit__.return_value = False
        connection.begin.return_value.__exit__.return_value = False
        connection.execution_options.return_value = connection
        connection.execute.side_effect = connection.exec_driver_sql.side_effect = self._execute
        return connection

    def _execute(self, statement: Any, *_: Any, **__: Any) -> MagicMock:
        sql = str(statement)
        if self.fails_on is not None and self.fails_on in sql:
            raise OperationalError(sql, {}, FakeDriverError(self.message))
        if created := re.search(r'CREATE DATABASE "?(\w+)', sql):
            self.created.append(created[1])
        if dropped := re.search(r'DROP DATABASE (?:IF EXISTS )?"?(\w+)', sql):
            self.dropped.append(dropped[1])
        self.most_at_once = max(self.most_at_once, len(self.created) - len(self.dropped))
        return MagicMock()

    @property
    def connected_databases(self) -> set[str]:
        return {engine.url.database for engine in self.connected}


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeServer:
    fake = FakeServer()
    monkeypatch.setattr(Engine, "connect", lambda engine: fake.connect(engine))
    return fake


# ---------------------------------------------------------------------------------------------------------------------
# The temporary database (criterion 2) and its tokenizer (criterion 5)
# ---------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("driver", ["postgresql", "postgresql+asyncpg"])
def test_temporary_database_is_new_on_the_same_server_and_dropped_afterwards(server: FakeServer, driver: str):
    server_url = SERVER_URL.replace("postgresql", driver)
    names = []
    for _ in range(2):
        with temporary_database(server_url) as yielded:
            url = make_url(yielded)
            assert server.created[-1] == url.database
            assert url.database not in server.dropped
        assert url.database is not None
        assert TEMPORARY.fullmatch(url.database)
        assert (url.username, url.password, url.host, url.port) == ("admin", PASSWORD, "db.invalid", 6543)
        names.append(url.database)

    assert names[0] != names[1]
    assert server.created == server.dropped == names
    assert server.connected_databases == {"postgres"}
    assert not any(engine.dialect.is_async for engine in server.connected)


@pytest.mark.parametrize("error", [RuntimeError("search broke"), KeyboardInterrupt()])
def test_temporary_database_is_dropped_after_an_error(server: FakeServer, error: BaseException):
    with pytest.raises(type(error)) as raised, temporary_database(SERVER_URL):
        raise error

    assert raised.value is error
    assert len(server.created) == 1
    assert server.dropped == server.created


@pytest.mark.parametrize("server_message", [None, "permission denied"])
@pytest.mark.parametrize("statement", ["CREATE DATABASE", "DROP DATABASE"])
def test_database_errors_show_the_message_of_the_server_but_not_the_url(
    server: FakeServer, statement: str, server_message: str | None
):
    server.fails_on, server.message = statement, server_message

    with pytest.raises(EvaluationError) as raised, temporary_database(SERVER_URL):
        pass

    message = str(raised.value)
    assert (server_message or "OperationalError") in message
    for secret in (PASSWORD, "s3cret", "db.invalid"):
        assert secret not in message
    if statement == "DROP DATABASE":
        assert server.created[0] in message, "the user has to know which database to drop by hand"


@pytest.mark.parametrize("tokenizer", TOKENIZERS)
def test_use_tokenizer_rebuilds_the_keyword_index(tokenizer: str):
    statements: list[str] = []
    engine: Any = create_mock_engine(
        "postgresql+psycopg://", lambda sql, *_: statements.append(str(getattr(sql, "compile", lambda **_: sql)()))
    )
    engine.exec_driver_sql = lambda sql, *_: statements.append(sql)

    use_tokenizer(engine, tokenizer)

    drops, creates = (
        [
            n
            for n, sql in enumerate(statements)
            if re.search(rf"{verb} INDEX.*\bidx_text_annotations_content_fts\b", sql)
        ]
        for verb in ("DROP", "CREATE")
    )
    assert len(creates) == 1
    assert drops and drops[-1] <= creates[0]
    created = statements[creates[0]]
    assert re.search(r"\btext_annotations USING pgroonga \(\"?content\"?\)", created)
    assert re.search(rf"tokenizer\s*=\s*'{tokenizer}'", created)


def test_use_tokenizer_refuses_an_unknown_name():
    connection = MagicMock()

    with pytest.raises(ValueError):
        use_tokenizer(connection, "TokenBigram'); DROP TABLE documents; --")

    assert connection.mock_calls == []


# ---------------------------------------------------------------------------------------------------------------------
# Scoring (criteria 2 to 6)
# ---------------------------------------------------------------------------------------------------------------------

DIMENSION = config.semantic_embedding_dimension

# Each question as written and short. In the parsed query, the quoted words are one term.
MARXISM, MARXISM_SHORT = "When did Marxism develop?", "marxism develop"
QUIXOTE, QUIXOTE_SHORT = 'Who wrote "Don Quixote" (novel)?', "wrote don quixote novel"
RAP, RAP_SHORT = "¿Cuál es el origen del rap?", "el origen del rap"
MORIGAMI, MORIGAMI_SHORT = "森上亜希子の出身はどこ", "森上亜希子の出身"
INCHES, INCHES_SHORT = 'Is 24" long?', "24 long"
ENGLISH = (MARXISM, MARXISM_SHORT, QUIXOTE, QUIXOTE_SHORT)

# The similarity of each sentence to MARXISM, MARXISM_SHORT, QUIXOTE and QUIXOTE_SHORT.
SIMILARITIES = {
    "Marxism is a theory.": (0.30, 0.10, 0.00, 0.22),
    "It developed in the 1840s.": (0.52, 0.41, 0.33, 0.00),
    "Marx wrote about it": (0.62, 0.38, 0.12, 0.12),
    "Capital is a book": (0.27, 0.47, 0.42, 0.22),
    "Cervantes wrote it": (0.17, 0.17, 0.72, 0.57),
    "Jazz is music": (0.23, 0.13, 0.28, 0.53),
    "Rain is wet": (0.08, 0.32, 0.03, 0.08),
}
ENGLISH_PASSAGES = {
    "p1": "Marxism is a theory. It developed in the 1840s.",
    "p2": "Marx wrote about it",
    "p3": "Capital is a book",
    "p4": "Cervantes wrote it",
    "o1": "Jazz is music",
    "o2": "Rain is wet",
}
OTHER_PASSAGES = {"x1": "uno", "x2": "dos", "x3": "tres"}

type Question = tuple[str, list[str], list[str]]
# Text of the question, mode, whether any word is enough, and tokenizer (None for semantic).
type Search = tuple[str, str, bool, str | None]


def write_language(folder: Path, language: str, questions: list[Question], passages: dict[str, str]) -> None:
    files = {
        "questions": [
            {"id": f"q{n}", "text": text, "relevant": relevant, "irrelevant": irrelevant}
            for n, (text, relevant, irrelevant) in enumerate(questions)
        ],
        "passages": [{"id": id_, "title": f"Title {id_}", "text": passages[id_]} for id_ in sorted(passages)],
    }
    for name, rows in files.items():
        lines = "".join(json.dumps(row) + "\n" for row in rows)
        (folder / f"{language}.{name}.jsonl").write_text(lines, encoding="utf-8")


@pytest.fixture
def sample_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "sample"
    folder.mkdir()
    questions: list[Question] = [(MARXISM, ["p1", "p2"], ["p3", "p4"]), (QUIXOTE, ["p4"], ["p1", "p2", "p3"])]
    write_language(folder, "en", questions, ENGLISH_PASSAGES)
    write_language(folder, "es", [(RAP, ["x1"], ["x2"])], OTHER_PASSAGES)
    write_language(folder, "ja", [(MORIGAMI, ["x1"], ["x2"])], OTHER_PASSAGES)
    (folder / "manifest.json").write_text("{}", encoding="utf-8")
    return folder


def terms(pgroonga: str) -> tuple[str, ...]:
    return tuple(re.findall(r'"((?:\\.|[^"\\])+)"', pgroonga))


class FakeSearch:
    """The model and the search results. ``rankings`` holds the passage of each sentence found, best first."""

    def __init__(self) -> None:
        self.rankings: dict[Search, list[str]] = {}
        self.errors: dict[Search, Exception] = {}
        self.calls: list[tuple[Search, list[float] | None, float]] = []
        self.databases: list[str] = []
        self.tokenizer: str | None = None
        written = (*ENGLISH, RAP, RAP_SHORT, MORIGAMI, MORIGAMI_SHORT, INCHES_SHORT)
        self._questions = {terms(parse_query(text).pgroonga): text for text in written}

    def store_passages(self, conn: Any, *_: Any, **__: Any) -> None:
        self.databases.append(conn.engine.url.database)
        self.tokenizer = CURRENT

    def use_tokenizer(self, conn: Any, tokenizer: str) -> None:
        assert conn.engine.url.database == self.databases[-1]
        self.tokenizer = tokenizer

    @staticmethod
    def vector(text: str) -> np.ndarray:
        """A unit vector. Each English question has its own axis, and a sentence its similarity on each axis."""
        vector = np.zeros(DIMENSION, dtype=np.float32)
        axes = {parse_query(question).semantic_text: n for n, question in enumerate(ENGLISH)}
        if text in axes:
            vector[axes[text]] = 1
        else:
            similarities = SIMILARITIES.get(text, (0, 0, 0, 0))
            vector[:4] = similarities
            vector[4] = np.sqrt(1 - np.sum(np.square(similarities)))
        return vector

    async def search_sentences(
        self,
        session: Any,
        query: SearchQuery,
        mode: str,
        embedding: list[float] | None,
        min_similarity: float,
        offset: int,
        limit: int,
    ) -> tuple[list[SentenceSearchItem], int]:
        assert session.get_bind().engine.url.database == self.databases[-1]
        operators = re.sub(r'"(?:\\.|[^"\\])+"', "", query.pgroonga).split()
        assert set(operators) <= {"OR"}, query.pgroonga
        words = terms(query.pgroonga)
        assert len(operators) in (0, len(words) - 1), query.pgroonga
        tokenizer = None if mode == "semantic" else self.tokenizer
        search = (self._questions[words], mode, bool(operators), tokenizer)
        self.calls.append((search, embedding, min_similarity))
        if search in self.errors:
            raise self.errors[search]
        found = self.rankings.get(search, [])
        items = [
            SentenceSearchItem(
                id=f"s{n}", document_id=id_, document_title="", text="", score=1 / (n + 1), matched_by=[], ranges=[]
            )
            for n, id_ in enumerate(found)
        ]
        return items[offset : offset + limit], len(items)


@pytest.fixture
def search(server: FakeServer, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSearch]:
    fake = FakeSearch()

    class FakeEmbedder:
        def __call__(self, texts: list[str], **_: Any) -> SimpleNamespace:
            return SimpleNamespace(sentence_embeddings=[fake.vector(text) for text in texts])

    async def search_sentences(repository: SearchRepository, *args: Any, **kwargs: Any) -> Any:
        return await fake.search_sentences(repository.session, *args, **kwargs)

    monkeypatch.setattr(SearchRepository, "search_sentences", search_sentences)
    monkeypatch.setattr(score_module, "Embedder", FakeEmbedder)
    monkeypatch.setattr(score_module, "store_passages", fake.store_passages)
    monkeypatch.setattr(score_module, "use_tokenizer", fake.use_tokenizer)
    # Not the default, to show that the setting is used.
    monkeypatch.setattr(config, "search_min_similarity", 0.37)
    yield fake


def printed_rows(output: str, language: str) -> list[list[str]]:
    """The cells of each line in the part of the output about a language."""
    parts = re.split(r"^(English|Spanish|Japanese): ", output, flags=re.MULTILINE)
    assert parts[1::2] == ["English", "Spanish", "Japanese"], output
    return [line.split() for line in parts[parts.index(language) + 1].splitlines()]


def assert_scores(
    output: str,
    language: str,
    setting: str,
    written: tuple[float, float],
    short: tuple[float, float],
    failed: tuple[int, int] = (0, 0),
) -> None:
    """Check the row of a setting (mode, words and tokenizer).

    Its columns are nDCG@10 and recall@100 as written, both for the short form, both differences, and the number of
    failed questions as written and short.
    """
    rows = [cells[3:] for cells in printed_rows(output, language) if cells[:3] == setting.split()]
    assert len(rows) == 1, f"{language} {setting}: {rows}\n{output}"
    differences = (short[0] - written[0], short[1] - written[1])
    assert [float(cell) for cell in rows[0]] == pytest.approx([*written, *short, *differences, *failed], abs=0.001)


def test_every_mode_is_scored_for_both_forms_of_each_question(
    search: FakeSearch, server: FakeServer, sample_dir: Path, capsys: pytest.CaptureFixture[str]
):
    # The discounts of ranks 1 to 3 are 1, 0.6309 and 0.5, so the ideal gain of two relevant passages is 1.6309.
    search.rankings = {
        (MARXISM, "semantic", False, None): ["p1", "p3", "p1", "p2"],  # 1.5 / 1.6309 = 0.9197, recall 1
        (MARXISM_SHORT, "semantic", False, None): ["p3", "p2"],  # 0.6309 / 1.6309 = 0.3869, recall 0.5
        (QUIXOTE_SHORT, "semantic", False, None): ["p1", "p2", "p4"],  # 0.5, recall 1
        (MARXISM, "keyword", True, MECAB): ["p3", "p1"],  # 0.3869, recall 0.5
        (MARXISM_SHORT, "keyword", True, MECAB): ["p1", "p1", "p2"],  # 1, recall 1
        (QUIXOTE_SHORT, "keyword", True, MECAB): ["o1", "p4"],  # 0.6309, recall 1
        (MARXISM, "hybrid", False, CURRENT): ["p2", "p1"],  # 1, recall 1
        (QUIXOTE, "hybrid", False, CURRENT): ["p3", "p4"],  # 0.6309, recall 1
        (MARXISM_SHORT, "hybrid", False, CURRENT): ["p1"],  # 1 / 1.6309 = 0.6131, recall 0.5
        (RAP, "keyword", True, BIGRAM): ["x3", "x1"],  # 0.6309, recall 1
        (RAP_SHORT, "keyword", True, BIGRAM): ["x1"],  # 1, recall 1
    }

    score(sample_dir, SERVER_URL)

    output = capsys.readouterr().out
    assert_scores(output, "English", "semantic - -", written=(0.4599, 0.5), short=(0.4434, 0.75))
    assert_scores(output, "English", f"keyword any {MECAB}", written=(0.1934, 0.25), short=(0.8155, 1.0))
    assert_scores(output, "English", f"hybrid all {CURRENT}", written=(0.8155, 1.0), short=(0.3066, 0.25))
    assert_scores(output, "English", f"keyword all {MECAB}", written=(0, 0), short=(0, 0))
    assert_scores(output, "Spanish", f"keyword any {BIGRAM}", written=(0.6309, 1), short=(1, 1))
    assert_scores(output, "Japanese", f"keyword any {BIGRAM}", written=(0, 0), short=(0, 0))

    # Every setting was searched, with the minimum of the API and the embedding of the question with all words.
    assert {call for call, _, _ in search.calls if call[0] in ENGLISH} == {
        *((question, "semantic", False, None) for question in ENGLISH),
        *(
            (question, mode, any_word, tokenizer)
            for question in ENGLISH
            for mode in ("keyword", "hybrid")
            for any_word in (False, True)
            for tokenizer in TOKENIZERS
        ),
    }
    assert {minimum for _, _, minimum in search.calls} == {0.37}
    for (question, mode, _, _), embedding, _ in search.calls:
        if mode != "keyword":
            assert embedding == pytest.approx(search.vector(parse_query(question).semantic_text).tolist())

    # One database at a time for each language, and never the one in the URL.
    assert len(set(search.databases)) == 3
    assert server.created == server.dropped == search.databases
    assert server.most_at_once == 1
    assert "live" not in server.connected_databases


def test_a_passage_after_many_sentences_of_another_is_still_ranked(
    search: FakeSearch, sample_dir: Path, capsys: pytest.CaptureFixture[str]
):
    search.rankings = {(QUIXOTE, "semantic", False, None): ["p3"] * 150 + ["p4"]}

    score(sample_dir, SERVER_URL)

    # p4 is the second passage: 0.6309 and recall 1 for one of the two questions.
    assert_scores(capsys.readouterr().out, "English", "semantic - -", written=(0.3155, 0.5), short=(0, 0))


def test_failed_questions_score_zero_and_are_counted(
    search: FakeSearch, sample_dir: Path, capsys: pytest.CaptureFixture[str]
):
    # As written, INCHES has an unclosed quote, which the API rejects.
    questions: list[Question] = [
        (MARXISM, ["p1", "p2"], ["p3"]),
        (QUIXOTE, ["p4"], ["p3"]),
        (INCHES, ["p1"], ["p3"]),
    ]
    write_language(sample_dir, "en", questions, ENGLISH_PASSAGES)
    search.errors = {(MARXISM, "keyword", True, BIGRAM): ServiceUnavailableException("The search took too long")}
    search.rankings = {
        (QUIXOTE, "keyword", True, BIGRAM): ["p4"],
        (INCHES_SHORT, "keyword", True, BIGRAM): ["p3", "p1"],
    }

    score(sample_dir, SERVER_URL)

    output = capsys.readouterr().out
    keyword = f"keyword any {BIGRAM}"
    assert_scores(output, "English", keyword, written=(1 / 3, 1 / 3), short=(0.2103, 1 / 3), failed=(2, 0))
    assert_scores(output, "English", f"keyword any {MECAB}", written=(0, 0), short=(0, 0), failed=(1, 0))
    assert_scores(output, "English", "semantic - -", written=(0, 0), short=(0, 0), failed=(1, 0))
    assert_scores(output, "Spanish", "semantic - -", written=(0, 0), short=(0, 0))


def test_any_other_error_stops_the_run_and_drops_the_database(search: FakeSearch, server: FakeServer, sample_dir: Path):
    search.errors = {(QUIXOTE, "hybrid", False, CURRENT): RuntimeError("index is broken")}

    with pytest.raises(RuntimeError, match="index is broken"):
        score(sample_dir, SERVER_URL)

    assert len(server.created) == 1
    assert server.dropped == server.created


def test_share_of_passages_kept_by_each_minimum_similarity(
    search: FakeSearch, sample_dir: Path, capsys: pytest.CaptureFixture[str]
):
    score(sample_dir, SERVER_URL)

    output = capsys.readouterr().out
    kept: dict[str, dict[str, list[float]]] = {}
    for language in ("English", "Spanish", "Japanese"):
        rows = [cells for cells in printed_rows(output, language) if cells and re.fullmatch(r"0\.\d\d", cells[0])]
        assert [cells[0] for cells in rows] == [f"0.{percent}" for percent in range(20, 71, 5)]
        assert {len(cells) for cells in rows} == {7}
        kept[language] = {cells[0]: [float(cell) for cell in cells[1:]] for cells in rows}

    # For English: relevant, judged irrelevant and other passages of the questions as written, then of the short ones.
    # The best sentence counts: p1 has similarities 0.52, 0.41, 0.33 and 0.22.
    for minimum, written, short in [
        ("0.25", (1, 3 / 5, 1 / 4), (1, 1 / 5, 2 / 4)),
        ("0.40", (1, 1 / 5, 0), (2 / 3, 1 / 5, 1 / 4)),
        ("0.55", (2 / 3, 0, 0), (1 / 3, 0, 0)),
        ("0.70", (1 / 3, 0, 0), (0, 0, 0)),
    ]:
        assert kept["English"][minimum] == pytest.approx([*written, *short], abs=0.001), f"minimum {minimum}"


# ---------------------------------------------------------------------------------------------------------------------
# The command line
# ---------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("problem", ["existing output", "no sample", "database"])
def test_command_reports_an_expected_error_with_exit_code_1(
    search: FakeSearch,
    server: FakeServer,
    sample_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    problem: str,
):
    monkeypatch.setattr(config, "database_url", SecretStr(SERVER_URL))
    missing = sample_dir.parent / "missing"
    arguments, expected = {
        "existing output": (["build-sample", "--output-dir", str(sample_dir)], str(sample_dir)),
        "no sample": (["score", str(missing)], str(missing)),
        "database": (["score", str(sample_dir)], "database"),
    }[problem]
    server.fails_on = "CREATE DATABASE"

    assert main(arguments) == 1

    captured = capsys.readouterr()
    message = captured.out + captured.err + caplog.text
    assert expected in message
    assert "Traceback" not in message
    assert "s3cret" not in message
