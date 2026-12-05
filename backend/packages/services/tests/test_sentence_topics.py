"""Story 083-sentence-topic-assignments, AC2-AC5: ``TopicRepository.recompute_sentence_topics``.

The ``AsyncSession`` is a fake (as in ``test_repository.py`` / ``test_topic_repository.py``) that records every executed
statement, commit and rollback in one event list, so the tests can check the statements run in one transaction. Each
statement is compiled with the PostgreSQL dialect and checked by kind, target table and the SQL it renders. The checks
avoid pinning whitespace, aliases or labels, so equivalent formulations of the same query pass.

``recompute_sentence_topics`` and ``SentenceTopicModel`` are looked up inside each test, so every test fails on its own
while they don't exist.
"""

import ast
import inspect
import math
import re
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.dml import Delete, Insert, Update
from sqlalchemy.sql.elements import TextClause

from lang3s.core import config
from lang3s.services.domain.topic import repository as topic_repository_module
from lang3s.services.domain.topic.repository import TopicRepository

THRESHOLD = 0.4321
TA = r"text_annotations(?:_\d+)?"
ST = r"sentence_topics(?:_\d+)?"
TOPICS = r"topics(?:_\d+)?"


# ====================================================================================================================
# Fake session
# ====================================================================================================================


class _Result:
    rowcount = 0

    def all(self) -> list[Any]:
        return []

    def scalar(self) -> Any:
        return None

    def scalars(self) -> Any:
        return iter(())


class _FakeSession:
    """Records ``("execute", statement)``, ``"commit"`` and ``"rollback"`` in order; can fail on the n-th execute."""

    def __init__(self, fail_on_execute: int | None = None, fail_on_commit: bool = False):
        self.events: list[Any] = []
        self.fail_on_execute = fail_on_execute
        self.fail_on_commit = fail_on_commit
        self.commit = AsyncMock(name="commit", side_effect=self._commit)
        self.rollback = AsyncMock(name="rollback", side_effect=self._rollback)
        self.flush = AsyncMock(name="flush")

    async def _commit(self) -> None:
        self.events.append("commit")
        if self.fail_on_commit:
            raise RuntimeError("commit failed")

    async def _rollback(self) -> None:
        self.events.append("rollback")

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> _Result:
        index = len(self.statements)
        self.events.append(("execute", statement))
        if self.fail_on_execute is not None and index == self.fail_on_execute:
            raise RuntimeError(f"statement {index} failed")
        return _Result()

    @property
    def statements(self) -> list[Any]:
        return [e[1] for e in self.events if isinstance(e, tuple)]

    def kinds(self) -> list[str]:
        return [e if isinstance(e, str) else type(e[1]).__name__ for e in self.events]


def _sql(statement: Any, literal: bool = True) -> str:
    kwargs = {"compile_kwargs": {"literal_binds": True}} if literal else {}
    return " ".join(str(statement.compile(dialect=postgresql.dialect(), **kwargs)).split())


def _params(statement: Any) -> dict[str, Any]:
    return dict(statement.compile(dialect=postgresql.dialect()).params)


def _split_top_level(text: str) -> list[str]:
    """Split on commas that are not inside parentheses."""
    parts: list[str] = []
    depth = 0
    current = ""
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += ch
    if current.strip():
        parts.append(current.strip())
    return parts


async def _recompute(session: _FakeSession, monkeypatch: pytest.MonkeyPatch, threshold: float = THRESHOLD) -> None:
    monkeypatch.setattr(config, "topic_model_similarity_threshold", threshold)
    await TopicRepository(session).recompute_sentence_topics()  # type: ignore[arg-type]


async def _statements(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any, Any]:
    session = _FakeSession()
    await _recompute(session, monkeypatch)
    assert len(session.statements) == 3, [_sql(s, literal=False) for s in session.statements]
    delete_stmt, insert_stmt, update_stmt = session.statements
    return delete_stmt, insert_stmt, update_stmt


def _insert_parts(insert_stmt: Any) -> tuple[list[str], dict[str, str], str]:
    """The INSERT's column list, the SELECT expression for each column, and the SELECT's FROM/WHERE remainder."""
    sql = _sql(insert_stmt)
    match = re.match(r"INSERT INTO sentence_topics \((?P<cols>[^)]*)\) (?P<select>SELECT .*)$", sql)
    assert match, sql
    columns = [c.strip() for c in match.group("cols").split(",")]
    select_sql = match.group("select")
    body = select_sql[len("SELECT ") :]
    depth = 0
    from_at = None
    for i in range(len(body)):
        if body[i] == "(":
            depth += 1
        elif body[i] == ")":
            depth -= 1
        elif depth == 0 and body.startswith(" FROM ", i):
            from_at = i
            break
    assert from_at is not None, select_sql
    expressions = _split_top_level(body[:from_at])
    assert len(expressions) == len(columns), (columns, expressions)
    return columns, dict(zip(columns, expressions)), body[from_at:]


# ====================================================================================================================
# AC3: delete, then one INSERT ... SELECT, then the count update, then one commit, all in one transaction
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac3_recompute_deletes_inserts_updates_then_commits_once(monkeypatch: pytest.MonkeyPatch):
    session = _FakeSession()

    await _recompute(session, monkeypatch)

    assert session.kinds() == ["Delete", "Insert", "Update", "commit"], session.kinds()
    assert session.commit.await_count == 1
    assert session.rollback.await_count == 0


def test_ac3_recompute_takes_no_arguments():
    method = TopicRepository.recompute_sentence_topics
    assert inspect.iscoroutinefunction(method)
    params = [p for p in inspect.signature(method).parameters.values() if p.name != "self"]
    assert params == [], params


@pytest.mark.anyio
async def test_ac3_delete_removes_every_sentence_topic_row(monkeypatch: pytest.MonkeyPatch):
    delete_stmt, _, _ = await _statements(monkeypatch)

    assert isinstance(delete_stmt, Delete)
    assert delete_stmt.table.name == "sentence_topics"
    assert delete_stmt.whereclause is None, _sql(delete_stmt)
    assert re.fullmatch(r"DELETE FROM sentence_topics", _sql(delete_stmt)), _sql(delete_stmt)


@pytest.mark.anyio
async def test_ac3_insert_is_a_single_insert_select_into_sentence_topics(monkeypatch: pytest.MonkeyPatch):
    _, insert_stmt, _ = await _statements(monkeypatch)

    assert isinstance(insert_stmt, Insert)
    assert not isinstance(insert_stmt, TextClause)
    assert insert_stmt.table.name == "sentence_topics"
    columns, _, rest = _insert_parts(insert_stmt)
    assert set(columns) == {"document_id", "sentence_id", "topic_id", "similarity"}, columns
    assert re.search(r"\btext_annotations\b", rest), rest
    assert re.search(r"\btopics\b", rest), rest
    # No VALUES list: the rows come from the SELECT, not from Python.
    assert " VALUES " not in _sql(insert_stmt)


@pytest.mark.anyio
async def test_ac3_insert_selects_the_sentence_its_document_its_topic_and_the_similarity(
    monkeypatch: pytest.MonkeyPatch,
):
    _, insert_stmt, _ = await _statements(monkeypatch)

    _, expressions, _ = _insert_parts(insert_stmt)

    assert re.fullmatch(rf"{TA}\.document_id(?: AS \w+)?", expressions["document_id"]), expressions
    assert re.fullmatch(rf"{TA}\.id(?: AS \w+)?", expressions["sentence_id"]), expressions
    assert re.fullmatch(rf"{TOPICS}\.id(?: AS \w+)?", expressions["topic_id"]), expressions
    similarity = expressions["similarity"]
    # The stored similarity is the cosine similarity, 1 - cosine distance, between the two embeddings.
    assert "<=>" in similarity, similarity
    assert re.search(r"\b1(?:\.0)?\s*-\s*\(?", similarity), similarity
    assert re.search(rf"{TA}\.embedding", similarity), similarity
    assert re.search(rf"{TOPICS}\.embedding", similarity), similarity


# ====================================================================================================================
# AC2: a sentence is assigned to every topic with cosine similarity >= the configured threshold; only the sentence rows
# that embedding_search would consider (type sentence, not a stopword) are assigned
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac2_insert_compares_cosine_similarity_with_ge_against_the_configured_threshold(
    monkeypatch: pytest.MonkeyPatch,
):
    _, insert_stmt, _ = await _statements(monkeypatch)

    sql = _sql(insert_stmt, literal=False)
    params = _params(insert_stmt)
    comparisons = re.findall(r">=\s*(?:CAST\()?%\((\w+)\)s", sql)
    assert comparisons, sql
    threshold_params = [name for name in comparisons if params.get(name) == pytest.approx(THRESHOLD)]
    assert threshold_params, (sql, params)
    # The >= conjunct compares just the cosine similarity of the sentence and topic embeddings with the threshold.
    literal = _sql(insert_stmt)
    ge_conjuncts = [c for c in _where_conjuncts(literal) if ">=" in c]
    assert len(ge_conjuncts) == 1, (ge_conjuncts, literal)
    left, _, right = ge_conjuncts[0].partition(">=")
    left, right = _strip_parens(left), _strip_parens(right)
    assert "<=>" in left, left
    assert re.fullmatch(rf"1(?:\.0)?\s*-\s*\(?\s*(?:{EMBEDDING_DISTANCE})\s*\)?", left), left
    assert re.fullmatch(rf"(?:CAST\()?{re.escape(str(THRESHOLD))}(?: AS [\w ]+\))?", right), right
    # The threshold is not hard coded as a distance (1 - threshold) or as a strict comparison.
    assert str(round(1 - THRESHOLD, 4)) not in literal, literal
    assert not re.search(r"(?<![<>=!])>\s*(?:CAST\()?" + re.escape(str(THRESHOLD)), literal), literal


@pytest.mark.anyio
async def test_ac2_insert_excludes_nan_similarity_from_zero_vector_embeddings(monkeypatch: pytest.MonkeyPatch):
    """A zero-vector embedding makes ``<=>`` return NaN, and PostgreSQL orders NaN above every float, so
    ``similarity >= threshold`` alone is TRUE for it. ``embedding_search`` (distance <= 1 - min) skips such rows, so
    the INSERT must exclude a NaN similarity (or distance) too, besides the ``>=`` threshold check."""
    _, insert_stmt, _ = await _statements(monkeypatch)

    sql = _sql(insert_stmt, literal=False)
    params = _params(insert_stmt)
    conjuncts = _where_conjuncts(sql)
    # The threshold check is still there.
    assert any(">=" in c and "<=>" in c for c in conjuncts), conjuncts
    nan_checks = [c for c in conjuncts if _is_not_nan_check(c, params)]
    assert nan_checks, (conjuncts, params)


EMBEDDING_DISTANCE = rf"{TA}\.embedding\s*<=>\s*{TOPICS}\.embedding|{TOPICS}\.embedding\s*<=>\s*{TA}\.embedding"


def _strip_parens(text: str) -> str:
    """Strip whitespace and the parentheses that wrap the whole expression."""
    text = text.strip()
    while text.startswith("(") and text.endswith(")") and _balanced(text[1:-1]):
        text = text[1:-1].strip()
    return text


def _balanced(text: str) -> bool:
    depth = 0
    for ch in text:
        depth += ch == "("
        depth -= ch == ")"
        if depth < 0:
            return False
    return depth == 0


def _split_top_level_and(text: str) -> list[str] | None:
    """Split on `` AND `` outside parentheses; ``None`` if the parentheses don't balance."""
    parts: list[str] = []
    depth = 0
    start = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0 and text[i : i + 5].upper() == " AND ":
            parts.append(text[start:i].strip())
            start = i + 5
            i += 5
            continue
        i += 1
    if depth != 0:
        return None
    parts.append(text[start:].strip())
    return parts


def _where_conjuncts(sql: str) -> list[str]:
    """The top-level ``AND`` conjuncts of the outermost WHERE clause (stripped of wrapping parentheses)."""
    depth = 0
    where_at = None
    for i, ch in enumerate(sql):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and sql.startswith(" WHERE ", i):
            where_at = i + len(" WHERE ")
    assert where_at is not None, sql
    parts = _split_top_level_and(sql[where_at:])
    assert parts is not None, sql
    flat: list[str] = []
    for part in parts:
        part = _strip_parens(part)
        nested = _split_top_level_and(part) or [part]
        flat.extend(_strip_parens(p) for p in nested)
    return flat


def _is_nan_operand(operand: str, params: dict[str, Any]) -> bool:
    operand = _strip_parens(operand)
    cast = re.fullmatch(r"CAST\((?P<inner>.+) AS [\w ]+\)", operand, re.IGNORECASE)
    if cast:
        operand = cast.group("inner").strip()
    operand = re.sub(r"::[\w ]+$", "", operand).strip()
    param = re.fullmatch(r"%\((\w+)\)s", operand)
    if param:
        value = params.get(param.group(1))
        if isinstance(value, float):
            return math.isnan(value)
        return isinstance(value, str) and value.strip().lower() == "nan"
    return operand.strip("'\"").lower() == "nan"


def _is_not_nan_check(conjunct: str, params: dict[str, Any]) -> bool:
    """``<similarity or distance> != NaN`` (or ``<>``, ``IS DISTINCT FROM``, ``NOT (... = NaN)``), either side."""
    text = conjunct
    negated = re.fullmatch(r"NOT\s*\((?P<inner>.+)\)", text, re.IGNORECASE)
    if negated:
        match = re.fullmatch(r"(?P<a>.+?)\s*(?<![<>!])=(?!=)\s*(?P<b>.+)", negated.group("inner"))
    else:
        match = re.fullmatch(r"(?P<a>.+?)\s*(?:!=|<>|\bIS DISTINCT FROM\b)\s*(?P<b>.+)", text, re.IGNORECASE)
    if not match:
        return False
    a, b = match.group("a"), match.group("b")
    for expr, other in ((a, b), (b, a)):
        if "<=>" in expr and re.search(EMBEDDING_DISTANCE, expr) and _is_nan_operand(other, params):
            return True
    return False


@pytest.mark.anyio
async def test_ac2_threshold_is_read_from_config_at_call_time(monkeypatch: pytest.MonkeyPatch):
    repo_session = _FakeSession()
    repo = TopicRepository(repo_session)  # type: ignore[arg-type]
    for value in (0.25, 0.875):
        monkeypatch.setattr(config, "topic_model_similarity_threshold", value)
        await repo.recompute_sentence_topics()
    inserts = [s for s in repo_session.statements if isinstance(s, Insert)]
    assert len(inserts) == 2
    for insert_stmt, value in zip(inserts, (0.25, 0.875), strict=True):
        assert value in [v for v in _params(insert_stmt).values() if isinstance(v, float)], _params(insert_stmt)


@pytest.mark.anyio
async def test_ac2_insert_keeps_only_sentence_rows(monkeypatch: pytest.MonkeyPatch):
    _, insert_stmt, _ = await _statements(monkeypatch)

    _, _, rest = _insert_parts(insert_stmt)
    assert re.search(rf"(?:lower\()?{TA}\.type\)?\s*=\s*'sentence'", rest), rest


@pytest.mark.anyio
async def test_ac2_insert_skips_stopwords_like_embedding_search(monkeypatch: pytest.MonkeyPatch):
    _, insert_stmt, _ = await _statements(monkeypatch)

    _, _, rest = _insert_parts(insert_stmt)
    assert re.search(
        rf"{TA}\.is_stopword\s+IS\s+(?:false|NOT\s+true)|{TA}\.is_stopword\s*=\s*false|NOT\s+{TA}\.is_stopword",
        rest,
        re.IGNORECASE,
    ), rest


@pytest.mark.anyio
async def test_ac2_every_sentence_is_compared_with_every_topic(monkeypatch: pytest.MonkeyPatch):
    """A sentence can have no topic or several: the SELECT pairs sentences with all topics (no LIMIT, no DISTINCT ON
    the sentence, no ranking that keeps only the best topic)."""
    _, insert_stmt, _ = await _statements(monkeypatch)

    _, _, rest = _insert_parts(insert_stmt)
    assert not re.search(r"\bLIMIT\b", rest, re.IGNORECASE), rest
    assert not re.search(r"\bDISTINCT ON\b", _sql(insert_stmt), re.IGNORECASE)
    assert not re.search(r"\b(?:row_number|rank|dense_rank)\s*\(", _sql(insert_stmt), re.IGNORECASE)
    assert not re.search(r"\bGROUP BY\b", rest, re.IGNORECASE), rest


# ====================================================================================================================
# AC4: in the same transaction, each topic's sentence_count and document_count are set from sentence_topics
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac4_update_sets_both_counts_on_every_topic(monkeypatch: pytest.MonkeyPatch):
    _, _, update_stmt = await _statements(monkeypatch)

    assert isinstance(update_stmt, Update)
    assert update_stmt.table.name == "topics"
    # Every topic is updated, so topics without assignments get 0 instead of keeping the capped write_topics counts.
    assert update_stmt.whereclause is None, _sql(update_stmt)
    sql = _sql(update_stmt)
    assert re.match(r"UPDATE topics SET ", sql), sql
    set_clause = sql[len("UPDATE topics SET ") :]
    assignments = _split_top_level(set_clause)
    by_column = {}
    for assignment in assignments:
        name, _, value = assignment.partition("=")
        by_column[name.strip()] = value.strip()
    assert {"sentence_count", "document_count"} <= set(by_column), by_column


@pytest.mark.anyio
async def test_ac4_sentence_count_counts_the_topics_assigned_sentences(monkeypatch: pytest.MonkeyPatch):
    _, _, update_stmt = await _statements(monkeypatch)

    value = _assignment(update_stmt, "sentence_count")
    assert re.search(r"\bcount\(", value, re.IGNORECASE), value
    assert not re.search(r"count\(DISTINCT\s+[\w.]*document_id", value, re.IGNORECASE), value
    assert re.search(rf"FROM {ST}\b", value), value
    assert _correlated_on_topic(value), value
    _assert_zero_when_no_rows(value)


@pytest.mark.anyio
async def test_ac4_document_count_counts_the_topics_distinct_documents(monkeypatch: pytest.MonkeyPatch):
    _, _, update_stmt = await _statements(monkeypatch)

    value = _assignment(update_stmt, "document_count")
    assert re.search(rf"count\(DISTINCT {ST}\.document_id\)", value, re.IGNORECASE), value
    assert re.search(rf"FROM {ST}\b", value), value
    assert _correlated_on_topic(value), value
    _assert_zero_when_no_rows(value)


def _assignment(update_stmt: Any, column: str) -> str:
    sql = _sql(update_stmt)
    set_clause = sql[len("UPDATE topics SET ") :]
    for assignment in _split_top_level(set_clause):
        name, _, value = assignment.partition("=")
        if name.strip() == column:
            return value.strip()
    raise AssertionError(f"{column} not set: {sql}")


def _correlated_on_topic(value: str) -> bool:
    return bool(
        re.search(rf"{ST}\.topic_id\s*=\s*topics\.id\b", value)
        or re.search(rf"\btopics\.id\s*=\s*{ST}\.topic_id", value)
    )


def _assert_zero_when_no_rows(value: str) -> None:
    """A grouped subquery returns NULL for a topic without rows; an ungrouped count returns 0. Either is fine with a
    coalesce to 0."""
    if re.search(r"\bGROUP BY\b", value, re.IGNORECASE):
        assert re.search(r"coalesce\(.*,\s*0\)", value, re.IGNORECASE), value


# ====================================================================================================================
# AC5: a failed recompute rolls back, so the previous assignments and counts stay, and the error propagates
# ====================================================================================================================


@pytest.mark.anyio
@pytest.mark.parametrize("failing", [0, 1, 2], ids=["delete", "insert", "update"])
async def test_ac5_a_failing_statement_rolls_back_without_commit_and_reraises(
    monkeypatch: pytest.MonkeyPatch, failing: int
):
    session = _FakeSession(fail_on_execute=failing)

    with pytest.raises(RuntimeError, match=f"statement {failing} failed"):
        await _recompute(session, monkeypatch)

    assert session.commit.await_count == 0
    assert session.rollback.await_count == 1
    assert session.events[-1] == "rollback"
    # Nothing ran after the failing statement.
    assert len(session.statements) == failing + 1


@pytest.mark.anyio
async def test_ac5_a_failing_commit_rolls_back_and_reraises(monkeypatch: pytest.MonkeyPatch):
    session = _FakeSession(fail_on_commit=True)

    with pytest.raises(RuntimeError, match="commit failed"):
        await _recompute(session, monkeypatch)

    assert session.kinds() == ["Delete", "Insert", "Update", "commit", "rollback"], session.kinds()


# ====================================================================================================================
# AC3: built with the SQLAlchemy expression API, never raw SQL
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac3_no_statement_is_raw_sql(monkeypatch: pytest.MonkeyPatch):
    session = _FakeSession()
    await _recompute(session, monkeypatch)

    assert session.statements, "nothing was executed"
    assert not any(isinstance(s, (str, TextClause)) for s in session.statements)


def test_ac3_repository_source_has_no_text_sql():
    assert hasattr(TopicRepository, "recompute_sentence_topics")
    tree = ast.parse(inspect.getsource(topic_repository_module))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("sqlalchemy"):
            assert "text" not in {alias.name for alias in node.names}, "raw text() SQL in the topic repository"
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            assert name not in {"text", "exec_driver_sql"}, f"raw SQL call {name}() in the topic repository"
