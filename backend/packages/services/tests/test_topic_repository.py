"""Story 082-topics-persisted, AC2 and AC3: ``TopicRepository.read_topics`` and ``TopicRepository.write_topics``.

The ``AsyncSession`` is a fake that records every executed statement (no database). Statements are inspected by kind
(Insert / Update / Delete), target table and the ids in their WHERE clause or executemany parameters, so the tests
don't depend on whether rows are written one at a time or in bulk.
"""

import re
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.dml import Delete, Insert, Update

from lang3s.core import config
from lang3s.ml.decomposition.online import OnlineReducer
from lang3s.nlp.pipeline.topic.typedefs import TopicInfo
from lang3s.nlp.schema.topic import Topic
from lang3s.services.domain.topic.repository import TopicRepository

DIM = config.semantic_embedding_dimension
_REDUCER = OnlineReducer(8)
TABLE = "topics"


def _vec(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    v = rng.standard_normal(DIM).astype(np.float32)
    return v / np.linalg.norm(v)


# ====================================================================================================================
# Fake session
# ====================================================================================================================


class _Row(tuple):
    """A result row usable both as ``row[0]`` and ``row.id``."""

    @property
    def id(self) -> int:
        return self[0]


class _Result:
    """Enough of SQLAlchemy's Result API to read inserted ids or selected rows whichever accessor is used."""

    def __init__(self, rows: list[Any], scalar_values: list[Any] | None = None):
        self._rows = rows
        self._scalars = scalar_values if scalar_values is not None else [r[0] for r in rows]

    # row access
    def all(self) -> list[Any]:
        return list(self._rows)

    def fetchall(self) -> list[Any]:
        return list(self._rows)

    def __iter__(self):
        return iter(list(self._rows))

    def one(self) -> Any:
        assert len(self._rows) == 1, self._rows
        return self._rows[0]

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def mappings(self) -> Any:
        return SimpleNamespace(all=lambda: [dict(id=r[0]) for r in self._rows])

    # scalar access
    def scalar_one(self) -> Any:
        assert len(self._scalars) == 1, self._scalars
        return self._scalars[0]

    def scalar(self) -> Any:
        return self._scalars[0] if self._scalars else None

    def scalar_one_or_none(self) -> Any:
        return self.scalar()

    def scalars(self) -> "_Scalars":
        return _Scalars(list(self._scalars))


class _Scalars:
    def __init__(self, values: list[Any]):
        self._values = values

    def all(self) -> list[Any]:
        return list(self._values)

    def __iter__(self):
        return iter(list(self._values))

    def first(self) -> Any:
        return self._values[0] if self._values else None

    def one(self) -> Any:
        assert len(self._values) == 1, self._values
        return self._values[0]


class _Begin:
    def __init__(self, session: "_FakeSession"):
        self.session = session

    async def __aenter__(self):
        self.session.begins += 1
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.session.committed_by_begin += 1
        return False


class _FakeSession:
    """Records statements; INSERT ... RETURNING gets ids from ``next_ids``; SELECT returns ``select_rows``."""

    def __init__(self, next_ids: list[int] | None = None, select_rows: list[Any] | None = None):
        self.next_ids = list(next_ids or [])
        self.select_rows = list(select_rows or [])
        self.executed: list[tuple[Any, Any]] = []
        self.begins = 0
        self.committed_by_begin = 0
        self.commit = AsyncMock(name="commit")
        self.rollback = AsyncMock(name="rollback")
        self.flush = AsyncMock(name="flush")
        self.add = MagicMock(name="add")
        self.add_all = MagicMock(name="add_all")
        self.fail_on: type | None = None

    def begin(self) -> _Begin:
        return _Begin(self)

    async def execute(self, statement: Any, params: Any = None, *args: Any, **kwargs: Any) -> _Result:
        self.executed.append((statement, params))
        if self.fail_on is not None and isinstance(statement, self.fail_on):
            raise RuntimeError("database write failed")
        if isinstance(statement, Insert):
            n = len(_insert_rows(statement, params))
            ids, self.next_ids = self.next_ids[:n], self.next_ids[n:]
            assert len(ids) == n, "test ran out of database ids"
            return _Result([_Row((i,)) for i in ids])
        if isinstance(statement, (Update, Delete)):
            return _Result([])
        return _Result(self.select_rows, scalar_values=self.select_rows)

    async def scalars(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        return (await self.execute(statement, *args, **kwargs)).scalars()

    async def stream_scalars(self, statement: Any, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover - helper
        self.executed.append((statement, None))
        rows = list(self.select_rows)

        class _Stream:
            def __aiter__(self):
                async def gen():
                    for r in rows:
                        yield r

                return gen()

            def partitions(self, size: int = 100):
                async def gen():
                    if rows:
                        yield rows

                return gen()

        return _Stream()

    # helpers
    def statements(self, kind: type) -> list[tuple[Any, Any]]:
        return [(s, p) for s, p in self.executed if isinstance(s, kind)]

    def single_transaction_committed(self) -> bool:
        commits = self.commit.await_count
        return (commits == 1 and self.begins == 0) or (
            self.begins == 1 and commits <= 1 and self.committed_by_begin == 1
        )


def _compiled_params(statement: Any) -> dict[str, Any]:
    return dict(statement.compile(dialect=postgresql.dialect()).params)


def _insert_rows(statement: Insert, params: Any) -> list[dict[str, Any]]:
    """The rows an INSERT writes, as ``{column: value}`` dicts (executemany params, multi-VALUES or single VALUES)."""
    if isinstance(params, (list, tuple)) and params:
        return [dict(p) for p in params]
    if isinstance(params, dict) and params:
        return [dict(params)]
    compiled = _compiled_params(statement)
    multi: dict[int, dict[str, Any]] = {}
    for key, value in compiled.items():
        m = re.fullmatch(r"(.+)_m(\d+)", key)
        if m:
            multi.setdefault(int(m.group(2)), {})[m.group(1)] = value
    if multi:
        return [multi[i] for i in sorted(multi)]
    return [compiled]


def _target_ids(statement: Any, params: Any) -> list[int]:
    """Ids an UPDATE or DELETE targets: from executemany parameters or from the literal WHERE clause."""
    ids: list[int] = []
    if isinstance(params, (list, tuple)):
        ids.extend(int(p["id"]) for p in params if "id" in p)
    elif isinstance(params, dict) and "id" in params:
        ids.append(int(params["id"]))
    if statement.whereclause is not None:
        where = str(statement.whereclause.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        assert "topics.id" in where, where
        ids.extend(int(x) for x in re.findall(r"-?\d+", where.replace("topics.id", "")))
    return ids


def _update_values(statement: Update, params: Any) -> list[dict[str, Any]]:
    if isinstance(params, (list, tuple)) and params:
        return [dict(p) for p in params]
    return [_compiled_params(statement)]


def _info(
    topic_id: int | None,
    name: str,
    *,
    existing: bool,
    seed: int,
    sentence_count: int = 10,
    document_count: int = 3,
    is_fixed: bool = False,
) -> TopicInfo:
    return TopicInfo(
        id=topic_id,
        name=name,
        is_fixed=is_fixed,
        embedding=_vec(seed),
        reduced_centroid=np.ones(8, dtype=np.float32) / np.sqrt(8),
        sentence_count=sentence_count,
        document_count=document_count,
        reducer=_REDUCER,
        min_sim_threshold=0.45,
        is_existing=existing,
    )


# ====================================================================================================================
# AC2: read_topics returns one Topic per row with its stored fields
# ====================================================================================================================


def _row(topic_id: int, name: str, seed: int, *, is_fixed: bool = False, sentences: int = 4, documents: int = 2):
    return SimpleNamespace(
        id=topic_id,
        name=name,
        is_fixed=is_fixed,
        embedding=_vec(seed),
        sentence_count=sentences,
        document_count=documents,
        created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 2, tzinfo=timezone.utc),
    )


@pytest.mark.anyio
async def test_ac2_read_topics_returns_one_topic_per_row_with_stored_fields():
    rows = [
        _row(7, "economy", 1, is_fixed=True, sentences=40, documents=9),
        _row(12, "sports", 2, sentences=11, documents=3),
    ]
    session = _FakeSession(select_rows=rows)

    topics = await TopicRepository(session).read_topics()  # type: ignore[arg-type]

    assert len(topics) == 2
    assert all(isinstance(t, Topic) for t in topics)
    by_id = {t.id: t for t in topics}
    assert set(by_id) == {7, 12}
    assert by_id[7].name == "economy"
    assert by_id[7].is_fixed is True
    assert by_id[7].sentence_count == 40
    assert by_id[7].document_count == 9
    np.testing.assert_allclose(np.asarray(by_id[7].embedding, dtype=np.float32), rows[0].embedding, rtol=1e-6)
    assert by_id[12].name == "sports"
    assert by_id[12].is_fixed is False
    assert by_id[12].sentence_count == 11
    assert by_id[12].document_count == 3
    np.testing.assert_allclose(np.asarray(by_id[12].embedding, dtype=np.float32), rows[1].embedding, rtol=1e-6)


@pytest.mark.anyio
async def test_ac2_read_topics_selects_from_the_topics_table_and_does_not_write():
    session = _FakeSession(select_rows=[_row(3, "t", 3)])

    await TopicRepository(session).read_topics()  # type: ignore[arg-type]

    assert session.executed, "read_topics ran no query"
    for statement, _ in session.executed:
        assert not isinstance(statement, (Insert, Update, Delete)), statement
        froms = " ".join(str(f) for f in getattr(statement, "get_final_froms", lambda: [])())
        assert TABLE in froms, froms
    session.commit.assert_not_awaited()


@pytest.mark.anyio
async def test_ac2_read_topics_with_no_rows_returns_an_empty_list():
    session = _FakeSession(select_rows=[])

    assert await TopicRepository(session).read_topics() == []  # type: ignore[arg-type]


# ====================================================================================================================
# AC3: write_topics inserts new topics, updates existing ones, deletes removed ones, in one transaction
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac3_new_topics_are_inserted_and_get_their_database_ids():
    new_a = _info(3, "alpha", existing=False, seed=10)  # local id from the topic collection, not a database id
    new_b = _info(4, "beta", existing=False, seed=11)
    session = _FakeSession(next_ids=[101, 102])

    written = await TopicRepository(session).write_topics([new_a, new_b], [])  # type: ignore[arg-type]

    inserts = session.statements(Insert)
    assert inserts, "no INSERT was executed"
    rows = []
    for statement, params in inserts:
        assert statement.table.name == TABLE
        rows.extend(_insert_rows(statement, params))
    assert [r["name"] for r in rows] == ["alpha", "beta"]
    for r in rows:
        assert r.get("id") is None, f"the database assigns ids; the insert sent id={r.get('id')!r}"
    assert {t.name: t.id for t in written} == {"alpha": 101, "beta": 102}
    assert not session.statements(Delete)


@pytest.mark.anyio
async def test_ac3_inserted_rows_carry_the_topic_fields():
    topic = _info(None, "alpha", existing=False, seed=10, sentence_count=17, document_count=6, is_fixed=True)
    session = _FakeSession(next_ids=[55])

    await TopicRepository(session).write_topics([topic], [])  # type: ignore[arg-type]

    (statement, params), *_ = session.statements(Insert)
    (row,) = _insert_rows(statement, params)
    assert row["name"] == "alpha"
    assert row["is_fixed"] is True
    assert row["sentence_count"] == 17
    assert row["document_count"] == 6
    np.testing.assert_allclose(np.asarray(row["embedding"], dtype=np.float32), topic.embedding, rtol=1e-3, atol=1e-3)


@pytest.mark.anyio
async def test_ac3_existing_topics_are_updated_by_id_not_inserted():
    old = _info(7, "economy", existing=True, seed=1, sentence_count=33, document_count=8)
    session = _FakeSession()

    written = await TopicRepository(session).write_topics([old], [])  # type: ignore[arg-type]

    assert not session.statements(Insert)
    updates = session.statements(Update)
    assert updates, "no UPDATE was executed"
    targeted: list[int] = []
    values: list[dict[str, Any]] = []
    for statement, params in updates:
        assert statement.table.name == TABLE
        targeted.extend(_target_ids(statement, params))
        values.extend(_update_values(statement, params))
    assert targeted == [7]
    (value,) = values
    assert value["name"] == "economy"
    assert value["sentence_count"] == 33
    assert value["document_count"] == 8
    assert [t.id for t in written] == [7]


@pytest.mark.anyio
async def test_ac3_removed_topics_are_deleted_by_id():
    keep = _info(7, "economy", existing=True, seed=1)
    gone_a = _info(9, "old-a", existing=True, seed=2)
    gone_b = _info(12, "old-b", existing=True, seed=3)
    session = _FakeSession()

    written = await TopicRepository(session).write_topics([keep], [gone_a, gone_b])  # type: ignore[arg-type]

    deletes = session.statements(Delete)
    assert deletes, "no DELETE was executed"
    deleted: list[int] = []
    for statement, params in deletes:
        assert statement.table.name == TABLE
        deleted.extend(_target_ids(statement, params))
    assert sorted(deleted) == [9, 12]
    assert [t.id for t in written] == [7]


@pytest.mark.anyio
async def test_ac3_removed_topics_never_stored_are_not_deleted():
    """A topic that was never written (is_existing false) only has a local id, which must not delete a stored row."""
    never_stored = _info(3, "fresh", existing=False, seed=4)
    stored = _info(9, "old", existing=True, seed=5)
    session = _FakeSession()

    await TopicRepository(session).write_topics([], [never_stored, stored])  # type: ignore[arg-type]

    deleted = [i for statement, params in session.statements(Delete) for i in _target_ids(statement, params)]
    assert deleted == [9]


@pytest.mark.anyio
async def test_ac3_mixed_write_returns_written_topics_with_database_ids_and_is_existing_true():
    old = _info(7, "economy", existing=True, seed=1)
    new = _info(8, "weather", existing=False, seed=2)
    removed = _info(4, "gone", existing=True, seed=3)
    session = _FakeSession(next_ids=[230])

    written = await TopicRepository(session).write_topics([old, new], [removed])  # type: ignore[arg-type]

    assert sorted((t.name, t.id) for t in written) == [("economy", 7), ("weather", 230)]
    assert all(t.is_existing is True for t in written)
    assert all(isinstance(t, TopicInfo) for t in written)
    # Fields the database does not store are kept on the returned topics, so the model can rebuild its index.
    by_name = {t.name: t for t in written}
    np.testing.assert_array_equal(by_name["weather"].reduced_centroid, new.reduced_centroid)
    assert by_name["weather"].reducer is new.reducer
    assert by_name["weather"].min_sim_threshold == new.min_sim_threshold


@pytest.mark.anyio
async def test_ac3_write_happens_in_one_transaction():
    old = _info(7, "economy", existing=True, seed=1)
    new = _info(None, "weather", existing=False, seed=2)
    removed = _info(4, "gone", existing=True, seed=3)
    session = _FakeSession(next_ids=[230])

    await TopicRepository(session).write_topics([old, new], [removed])  # type: ignore[arg-type]

    assert session.statements(Insert) and session.statements(Update) and session.statements(Delete)
    assert session.single_transaction_committed(), (session.commit.await_count, session.begins)


@pytest.mark.anyio
async def test_ac3_a_failed_statement_does_not_commit_and_reaches_the_caller():
    old = _info(7, "economy", existing=True, seed=1)
    new = _info(None, "weather", existing=False, seed=2)
    removed = _info(4, "gone", existing=True, seed=3)
    session = _FakeSession(next_ids=[230])
    session.fail_on = Delete

    with pytest.raises(RuntimeError, match="database write failed"):
        await TopicRepository(session).write_topics([old, new], [removed])  # type: ignore[arg-type]

    session.commit.assert_not_awaited()
    assert session.committed_by_begin == 0


@pytest.mark.anyio
async def test_ac3_empty_write_returns_no_topics_and_changes_nothing():
    session = _FakeSession()

    written = await TopicRepository(session).write_topics([], [])  # type: ignore[arg-type]

    assert written == []
    assert not session.statements(Insert)
    assert not session.statements(Update)
    assert all(not _target_ids(s, p) for s, p in session.statements(Delete))


def test_ac3_repository_uses_the_expression_api_not_text_sql():
    import inspect

    from lang3s.services.domain.topic import repository

    source = inspect.getsource(repository)
    assert not re.search(r"\btext\(", source), "no textual SQL"
    assert not re.search(r"\b(?:INSERT INTO|UPDATE topics|DELETE FROM)\b", source, re.IGNORECASE)
    assert callable(getattr(repository.TopicRepository, "write_topics", None))


# ====================================================================================================================
# AC2 (review T3): a real pgvector HalfVector embedding (what the HALFVEC column returns) is read into a numpy array
# ====================================================================================================================


@pytest.mark.anyio
async def test_t3_read_topics_turns_a_halfvector_embedding_into_a_numpy_array():
    from pgvector import HalfVector

    stored = _vec(21)
    row = _row(7, "economy", 21)
    row.embedding = HalfVector(stored.tolist())
    session = _FakeSession(select_rows=[row])

    (topic,) = await TopicRepository(session).read_topics()  # type: ignore[arg-type]

    assert isinstance(topic.embedding, np.ndarray)
    assert topic.embedding.shape == (DIM,)
    np.testing.assert_array_equal(topic.embedding.astype(np.float32), stored.astype(np.float16).astype(np.float32))
    assert topic.id == 7 and topic.name == "economy"


# ====================================================================================================================
# AC3 (review T4): update values, rollback on failure without mutating inputs, no DELETE for never-stored topics
# ====================================================================================================================


@pytest.mark.anyio
async def test_t4_update_values_include_is_fixed_and_embedding():
    old = _info(7, "economy", existing=True, seed=1, is_fixed=True)
    session = _FakeSession()

    await TopicRepository(session).write_topics([old], [])  # type: ignore[arg-type]

    (statement, params), *_ = session.statements(Update)
    (value,) = _update_values(statement, params)
    assert value["is_fixed"] is True
    np.testing.assert_allclose(np.asarray(value["embedding"], dtype=np.float32), old.embedding, rtol=1e-3, atol=1e-3)


@pytest.mark.anyio
async def test_t4_a_failed_statement_rolls_back_and_leaves_the_input_topics_unchanged():
    old = _info(7, "economy", existing=True, seed=1)
    new = _info(3, "weather", existing=False, seed=2)
    removed = _info(4, "gone", existing=True, seed=3)
    session = _FakeSession(next_ids=[230])
    session.fail_on = Delete

    with pytest.raises(RuntimeError, match="database write failed"):
        await TopicRepository(session).write_topics([old, new], [removed])  # type: ignore[arg-type]

    if session.begins == 0:
        session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()
    assert (old.id, old.is_existing) == (7, True)
    assert (new.id, new.is_existing) == (3, False)
    assert (removed.id, removed.is_existing) == (4, True)


@pytest.mark.anyio
async def test_t4_to_remove_with_only_never_stored_topics_executes_no_delete():
    never_a = _info(3, "fresh-a", existing=False, seed=4)
    never_b = _info(5, "fresh-b", existing=False, seed=5)
    session = _FakeSession()

    await TopicRepository(session).write_topics([], [never_a, never_b])  # type: ignore[arg-type]

    assert session.statements(Delete) == []
