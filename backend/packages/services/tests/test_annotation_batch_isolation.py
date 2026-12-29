"""Story 032-annotation-batch-isolation: one bad file doesn't fail its whole annotation batch.

Interface under test (agreed design):

- ``lang3s.core.schema.MAX_DOC_ID_LENGTH = 255``. ``File.doc_id`` has ``max_length=MAX_DOC_ID_LENGTH`` (``None`` is
  still allowed), so ``POST /job/annotate`` with a longer ID returns 422.
- ``DocumentModel.id`` is ``String(255)``; ``texts.document_id`` and ``text_annotations.document_id`` follow it.
- Alembic revision ``0003_widen_document_id`` (``down_revision = "0002_add_jobs_table"``), the head until story 061. Its
  ``upgrade()`` emits ``ALTER TABLE ... ALTER COLUMN ... TYPE VARCHAR(255)`` for ``documents.id``,
  ``texts.document_id`` and ``text_annotations.document_id`` without dropping tables or deleting rows; ``downgrade()``
  emits ``VARCHAR(22)`` for the same three columns.
- ``lang3s.services.apps.annotation.SaveResult``: a result object built with keyword arguments
  ``SaveResult(saved=[...], failed=[...])``. ``saved: list[Document]`` holds the committed documents in input order;
  ``failed: list[Document]`` holds the rejected ``Document`` objects themselves (not their IDs), in input order.
- ``save_docs_to_db(docs, session) -> SaveResult``:
  1. Within the batch the first ``Document`` per ID is kept; later duplicates go to ``failed``.
  2. One SELECT of ``DocumentModel.id`` for the batch IDs (``session.execute`` or ``session.scalars``). Documents
     whose ID already exists go to ``failed`` and are never added, merged or deleted.
  3. The rest are added and flushed in one go with no savepoint (``begin_nested`` not called), then committed once.
  4. If that flush/commit raises ``IntegrityError`` (a concurrent insert), the session is rolled back and the
     remaining documents are retried one at a time, each inside ``session.begin_nested()``. Those that raise
     ``IntegrityError`` go to ``failed``; the others are saved and committed.
- ``annotation_worker`` records ``completed = len(files) - len(result.failed)`` and ``failed = len(result.failed)``
  on the job and in ``WorkerResult``, and passes only ``result.saved`` to ``write_batch_snapshot`` (story 050, which
  replaced ``send_annotations_to_analytics_db``) and to the topic queue. Errors after the commit (Parquet snapshot,
  topic tasks or ``publish_event``) are logged through the module logger and don't turn saved documents into failures.

``save_docs_to_db`` runs against an in-memory ``FakeSession``. The worker tests use the stand-in database and the fake
Redis of ``annotation_standins.py``.
"""

import datetime
import io
import re
from collections import namedtuple
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import alembic.context
import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from annotation_standins import WorkerHarness, annotated_document
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from redis_standin import FakeRedis
from sqlalchemy import Select
from sqlalchemy.exc import IntegrityError

import lang3s.core.schema as core_schema
from lang3s.core.schema import File, Job, JobAnnotateRequest, JobStatus, JobType
from lang3s.nlp.schema import Document
from lang3s.services.apps import annotation as annotation_app
from lang3s.services.apps.main import global_coded_exception_handler
from lang3s.services.common.base_model import Base
from lang3s.services.common.deps import get_redis_client
from lang3s.services.common.event import EventType
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.common.text_models import DocumentModel
from lang3s.services.db import import_models
from lang3s.services.domain.job import queue as job_queue
from lang3s.services.domain.job.router import get_jobs_repository, jobs_router

SERVICES_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = SERVICES_DIR / "alembic.ini"
NEW_REVISION = "0003_widen_document_id"
WIDENED_COLUMNS = (("documents", "id"), ("texts", "document_id"), ("text_annotations", "document_id"))


def _max_doc_id_length() -> int:
    return getattr(core_schema, "MAX_DOC_ID_LENGTH")


def _doc(doc_id: str, content: str = "Hello world.") -> Document:
    return annotated_document(doc_id, content=content)


def _make_job(*, job_id: int = 1, user_id: str = "owner-1", metadata_json: dict[str, Any] | None = None) -> Job:
    now = datetime.datetime(2026, 11, 28, 12, 0, tzinfo=datetime.timezone.utc)
    return Job(
        id=job_id,
        name=f"Job {job_id}",
        status=JobStatus.Running,
        type_=JobType.Annotation,
        user_id=user_id,
        total=10,
        completed=0,
        failed=0,
        metadata_json=metadata_json or {},
        created_at=now,
        started_at=now,
    )


# --------------------------------------------------------------------------------------------------------------------
# AC1: document IDs are limited to and stored as 255 characters
# --------------------------------------------------------------------------------------------------------------------


def test_ac1_max_doc_id_length_is_255():
    assert _max_doc_id_length() == 255


def test_ac1_file_doc_id_accepts_255_chars_and_none():
    assert File(content="x", doc_id="a" * 255).doc_id == "a" * 255
    assert File(content="x").doc_id is None
    assert File(content="x", doc_id=None).doc_id is None


def test_ac1_file_doc_id_rejects_256_chars():
    with pytest.raises(ValidationError):
        File(content="x", doc_id="a" * 256)
    with pytest.raises(ValidationError):
        JobAnnotateRequest.model_validate({"id": 1, "files": [{"content": "x", "doc_id": "a" * 256}]})


def test_ac1_file_schema_advertises_doc_id_max_length():
    schema = File.model_json_schema()
    doc_id_schema = schema["properties"]["doc_id"]
    lengths = [opt.get("maxLength") for opt in doc_id_schema.get("anyOf", [doc_id_schema])]
    assert 255 in lengths


def test_ac1_document_model_id_is_255_chars():
    assert DocumentModel.__table__.c.id.type.length == 255  # type: ignore[attr-defined]


@pytest.mark.parametrize(("table", "column"), WIDENED_COLUMNS)
def test_ac1_document_id_columns_resolve_to_255_chars(table: str, column: str):
    import_models()
    col = Base.metadata.tables[table].c[column]
    assert getattr(col.type, "length", None) == 255


def test_ac1_generated_ids_keep_22_chars():
    """Out of scope guard: ``texts.id`` and ``text_annotations.id`` are not widened."""
    import_models()
    assert getattr(Base.metadata.tables["texts"].c["id"].type, "length", None) == 22
    assert getattr(Base.metadata.tables["text_annotations"].c["id"].type, "length", None) == 22


def _build_test_client(user: AuthedUser, repo: AsyncMock, redis: AsyncMock) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def coded_handler(request: Any, exc: CodedException) -> Any:  # pyright: ignore[reportUnusedFunction]
        return await global_coded_exception_handler(request, exc)

    app.include_router(jobs_router)
    app.dependency_overrides[require_auth] = lambda: user
    app.dependency_overrides[get_jobs_repository] = lambda: repo
    app.dependency_overrides[get_redis_client] = lambda: redis
    return TestClient(app)


def _annotate_client() -> tuple[TestClient, AsyncMock]:
    admin = AuthedUser(user_id="admin-1", role="admin", permissions={"job": ["list", "get", "delete", "create"]})
    job = _make_job(job_id=9, user_id="owner-1")
    repo = AsyncMock()
    repo.get.return_value = job
    repo.annotate.return_value = job
    redis = AsyncMock()
    redis.publish_message = AsyncMock(return_value=1)
    return _build_test_client(admin, repo, redis), repo


def test_ac1_annotate_route_rejects_doc_id_longer_than_255_with_422():
    client, repo = _annotate_client()
    resp = client.post("/job/annotate", json={"id": 9, "files": [{"content": "x", "doc_id": "a" * 256}]})
    assert resp.status_code == 422
    repo.annotate.assert_not_awaited()


def test_ac1_annotate_route_accepts_doc_id_of_255():
    client, repo = _annotate_client()
    resp = client.post("/job/annotate", json={"id": 9, "files": [{"content": "x", "doc_id": "a" * 255}]})
    assert resp.status_code == 200
    repo.annotate.assert_awaited_once()


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))


def test_ac1_widen_document_id_revision_follows_0002():
    script = _script()
    # Story 061 adds 0004_add_reannotation_job_type on top, so 0003 is in the history rather than the head.
    assert NEW_REVISION in {r.revision for r in script.walk_revisions()}
    rev = script.get_revision(NEW_REVISION)
    assert rev is not None
    assert rev.down_revision == "0002_add_jobs_table"


def _offline_sql(monkeypatch: pytest.MonkeyPatch, direction: str) -> str:
    script = _script()
    assert NEW_REVISION in {r.revision for r in script.walk_revisions()}, "revision 0003_widen_document_id missing"
    rev = script.get_revision(NEW_REVISION)
    assert rev is not None
    monkeypatch.setattr(alembic.context, "is_offline_mode", lambda: True)
    buf = io.StringIO()
    ctx = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": buf, "literal_binds": True},
    )
    with Operations.context(ctx):
        getattr(rev.module, direction)()
    return buf.getvalue()


def _alter_type_pattern(table: str, column: str, length: int) -> re.Pattern[str]:
    return re.compile(
        rf'ALTER\s+TABLE\s+(?:ONLY\s+)?"?{table}"?\s+ALTER\s+COLUMN\s+"?{column}"?\s+'
        rf"(?:SET\s+DATA\s+)?TYPE\s+VARCHAR\(\s*{length}\s*\)",
        re.IGNORECASE,
    )


def _assert_keeps_rows(sql: str) -> None:
    assert not re.search(r"\bDROP\s+TABLE\b", sql, re.IGNORECASE), sql
    assert not re.search(r"\bDELETE\s+FROM\b", sql, re.IGNORECASE), sql
    assert not re.search(r"\bTRUNCATE\b", sql, re.IGNORECASE), sql


def test_ac1_widen_document_id_upgrade_alters_columns_to_255_and_keeps_rows(monkeypatch: pytest.MonkeyPatch):
    sql = _offline_sql(monkeypatch, "upgrade")
    for table, column in WIDENED_COLUMNS:
        assert _alter_type_pattern(table, column, 255).search(sql), f"{table}.{column} not widened:\n{sql}"
    _assert_keeps_rows(sql)
    # Generated IDs are out of scope.
    assert not _alter_type_pattern("texts", "id", 255).search(sql)
    assert not _alter_type_pattern("text_annotations", "id", 255).search(sql)


def test_ac1_widen_document_id_downgrade_restores_22_chars(monkeypatch: pytest.MonkeyPatch):
    sql = _offline_sql(monkeypatch, "downgrade")
    for table, column in WIDENED_COLUMNS:
        assert _alter_type_pattern(table, column, 22).search(sql), f"{table}.{column} not narrowed:\n{sql}"
    _assert_keeps_rows(sql)


# --------------------------------------------------------------------------------------------------------------------
# AC2 / AC3: save_docs_to_db isolates existing and duplicate document IDs
# --------------------------------------------------------------------------------------------------------------------

_Row = namedtuple("_Row", ["id"])


class _FakeScalars:
    def __init__(self, ids: list[str]) -> None:
        self._ids = ids

    def all(self) -> list[str]:
        return list(self._ids)

    def __iter__(self) -> Any:
        return iter(self._ids)


class _FakeResult:
    def __init__(self, ids: list[str]) -> None:
        self._ids = ids

    def scalars(self) -> _FakeScalars:
        return _FakeScalars(self._ids)

    def all(self) -> list[_Row]:
        return [_Row(i) for i in self._ids]

    def __iter__(self) -> Any:
        return iter(self.all())


def _integrity_error() -> IntegrityError:
    return IntegrityError("INSERT INTO documents", {}, Exception("duplicate key value violates unique constraint"))


class FakeSession:
    """In-memory stand-in for ``AsyncSession``.

    ``existing`` IDs are already in the table and are returned by the SELECT. ``racing`` IDs are not returned by the
    SELECT but a concurrent insert makes any flush that includes them raise ``IntegrityError``.
    """

    def __init__(self, existing: set[str] | None = None, racing: set[str] | None = None) -> None:
        self.existing = set(existing or ())
        self.racing = set(racing or ())
        self.pending: list[Any] = []
        self.flushed: list[Any] = []
        self.committed_ids: list[str] = []
        self.added_ids: list[str] = []
        self.statements: list[Any] = []
        self.events: list[str] = []
        self.commits = 0
        self.rollbacks = 0
        self.explicit_flushes = 0
        self.begin_nested_calls = 0
        self.merge = MagicMock(name="merge")
        self.delete = AsyncMock(name="delete")

    # Queries -----------------------------------------------------------------------------------------------------
    async def execute(self, stmt: Any, *_a: Any, **_kw: Any) -> _FakeResult:
        self.statements.append(stmt)
        self.events.append("select")
        return _FakeResult(sorted(self.existing))

    async def scalars(self, stmt: Any, *_a: Any, **_kw: Any) -> _FakeScalars:
        self.statements.append(stmt)
        self.events.append("select")
        return _FakeScalars(sorted(self.existing))

    # Unit of work ------------------------------------------------------------------------------------------------
    def add(self, obj: Any, *_a: Any, **_kw: Any) -> None:
        self.pending.append(obj)
        self.added_ids.append(obj.id)
        self.events.append(f"add:{obj.id}")

    def add_all(self, objs: Any) -> None:
        for obj in objs:
            self.add(obj)

    async def do_flush(self) -> None:
        conflicts = self.existing | self.racing
        if any(obj.id in conflicts for obj in self.pending):
            raise _integrity_error()
        self.flushed.extend(self.pending)
        self.pending = []

    async def flush(self, *_a: Any, **_kw: Any) -> None:
        self.explicit_flushes += 1
        self.events.append("flush")
        await self.do_flush()

    async def commit(self) -> None:
        self.events.append("commit")
        await self.do_flush()
        self.commits += 1
        self.committed_ids.extend(obj.id for obj in self.flushed)
        self.flushed = []

    async def rollback(self) -> None:
        self.events.append("rollback")
        self.rollbacks += 1
        self.pending = []
        self.flushed = []

    def begin_nested(self) -> "_FakeSavepoint":
        self.begin_nested_calls += 1
        self.events.append("begin_nested")
        return _FakeSavepoint(self)


class _FakeSavepoint:
    """Supports both ``async with session.begin_nested():`` and ``sp = await session.begin_nested()``."""

    def __init__(self, session: FakeSession) -> None:
        self.session = session
        self.pending_mark = len(session.pending)
        self.flushed_mark = len(session.flushed)

    def _restore(self) -> None:
        self.session.pending = self.session.pending[: self.pending_mark]
        self.session.flushed = self.session.flushed[: self.flushed_mark]

    async def _start(self) -> "_FakeSavepoint":
        return self

    def __await__(self) -> Any:
        return self._start().__await__()

    async def __aenter__(self) -> "_FakeSavepoint":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if exc is None:
            try:
                await self.session.do_flush()
            except IntegrityError:
                self._restore()
                raise
            return False
        self._restore()
        return False

    async def commit(self) -> None:
        try:
            await self.session.do_flush()
        except IntegrityError:
            self._restore()
            raise

    async def rollback(self) -> None:
        self._restore()


async def _save(docs: list[Document], session: FakeSession) -> Any:
    """Save and commit. Story 195: the worker commits the documents together with the job's counts."""
    result = await annotation_app.save_docs_to_db(docs, session)  # type: ignore[arg-type]
    if session.commits == 0:
        await session.commit()
    return result


def _ids(docs: list[Document]) -> list[str]:
    return [d.id for d in docs]


def _assert_untouched(session: FakeSession, doc_id: str) -> None:
    assert doc_id not in session.added_ids
    assert doc_id not in session.committed_ids
    session.merge.assert_not_called()
    session.delete.assert_not_awaited()
    assert all(isinstance(stmt, Select) for stmt in session.statements), "only SELECTs may touch existing rows"


def test_ac2_save_result_holds_saved_and_failed_documents():
    save_result = getattr(annotation_app, "SaveResult")
    a, b = _doc("a"), _doc("b")
    result = save_result(saved=[a], failed=[b])
    assert result.saved == [a]
    assert result.failed == [b]


@pytest.mark.anyio
async def test_ac2_save_skips_existing_id_and_saves_the_rest():
    docs = [_doc("a"), _doc("b"), _doc("c")]
    session = FakeSession(existing={"b"})

    result = await _save(docs, session)

    assert result is not None
    assert _ids(result.saved) == ["a", "c"]
    assert len(result.failed) == 1 and result.failed[0] is docs[1]
    assert session.committed_ids == ["a", "c"]
    _assert_untouched(session, "b")


@pytest.mark.anyio
async def test_ac2_save_looks_up_existing_ids_with_one_select_of_document_ids():
    docs = [_doc("a"), _doc("b"), _doc("c")]
    session = FakeSession(existing={"b"})

    await _save(docs, session)

    assert len(session.statements) == 1
    stmt = session.statements[0]
    assert isinstance(stmt, Select)
    sql = str(stmt.compile())
    assert re.search(r"documents\.id", sql), sql
    assert re.search(r"\bIN\b", sql, re.IGNORECASE), sql
    assert session.events.index("select") < min(i for i, e in enumerate(session.events) if e.startswith("add:"))


@pytest.mark.anyio
async def test_ac2_save_fast_path_adds_all_then_flushes_once_without_savepoints_and_commits_once():
    docs = [_doc("a"), _doc("b"), _doc("c")]
    session = FakeSession(existing={"b"})

    await _save(docs, session)

    assert session.begin_nested_calls == 0
    assert session.rollbacks == 0
    assert session.commits == 1
    assert session.explicit_flushes <= 1
    add_positions = [i for i, e in enumerate(session.events) if e.startswith("add:")]
    first_write = min(i for i, e in enumerate(session.events) if e in ("flush", "commit"))
    assert max(add_positions) < first_write, session.events


@pytest.mark.anyio
async def test_ac2_save_with_no_conflicts_saves_everything():
    docs = [_doc("a"), _doc("b")]
    session = FakeSession()

    result = await _save(docs, session)

    assert _ids(result.saved) == ["a", "b"]
    assert result.failed == []
    assert session.committed_ids == ["a", "b"]
    assert session.begin_nested_calls == 0
    assert session.commits == 1


@pytest.mark.anyio
async def test_ac2_save_with_every_id_existing_fails_all_and_adds_nothing():
    docs = [_doc("a"), _doc("b")]
    session = FakeSession(existing={"a", "b"})

    result = await _save(docs, session)

    assert result.saved == []
    assert [id(d) for d in result.failed] == [id(d) for d in docs]
    assert session.added_ids == []
    assert session.committed_ids == []


@pytest.mark.anyio
async def test_ac2_save_of_empty_batch_returns_empty_result():
    session = FakeSession()

    result = await _save([], session)

    assert result.saved == []
    assert result.failed == []
    assert session.added_ids == []


@pytest.mark.anyio
async def test_ac2_save_retries_one_by_one_in_savepoints_when_bulk_flush_hits_concurrent_insert():
    docs = [_doc("a"), _doc("race"), _doc("c")]
    session = FakeSession(racing={"race"})

    result = await _save(docs, session)

    assert _ids(result.saved) == ["a", "c"]
    assert len(result.failed) == 1 and result.failed[0] is docs[1]
    assert session.rollbacks >= 1
    assert session.begin_nested_calls == 3
    assert sorted(session.committed_ids) == ["a", "c"]
    assert session.commits == 1
    first_rollback = session.events.index("rollback")
    assert session.events.index("begin_nested") > first_rollback


@pytest.mark.anyio
async def test_ac2_save_retry_skips_ids_already_known_to_exist():
    """An ID rejected by the SELECT is never retried in a savepoint after a race on another ID."""
    docs = [_doc("a"), _doc("old"), _doc("race"), _doc("d")]
    session = FakeSession(existing={"old"}, racing={"race"})

    result = await _save(docs, session)

    assert _ids(result.saved) == ["a", "d"]
    assert {id(d) for d in result.failed} == {id(docs[1]), id(docs[2])}
    assert session.begin_nested_calls == 3
    _assert_untouched(session, "old")


@pytest.mark.anyio
async def test_ac3_save_keeps_first_of_duplicate_ids_in_batch():
    first = _doc("dup", "first")
    second = _doc("dup", "second")
    other = _doc("x")
    session = FakeSession()

    result = await _save([first, second, other], session)

    assert _ids(result.saved) == ["dup", "x"]
    assert result.saved[0] is first
    assert len(result.failed) == 1 and result.failed[0] is second
    assert session.added_ids == ["dup", "x"]
    assert session.committed_ids == ["dup", "x"]
    assert session.begin_nested_calls == 0


@pytest.mark.anyio
async def test_ac3_save_rejects_every_later_duplicate():
    docs = [_doc("dup", "1"), _doc("dup", "2"), _doc("dup", "3")]
    session = FakeSession()

    result = await _save(docs, session)

    assert len(result.saved) == 1 and result.saved[0] is docs[0]
    assert [id(d) for d in result.failed] == [id(docs[1]), id(docs[2])]
    assert session.added_ids == ["dup"]


@pytest.mark.anyio
async def test_ac2_ac3_duplicate_of_existing_id_fails_both_copies():
    docs = [_doc("old", "1"), _doc("old", "2"), _doc("new")]
    session = FakeSession(existing={"old"})

    result = await _save(docs, session)

    assert _ids(result.saved) == ["new"]
    assert {id(d) for d in result.failed} == {id(docs[0]), id(docs[1])}
    _assert_untouched(session, "old")


# --------------------------------------------------------------------------------------------------------------------
# AC2 / AC3 / AC4: annotation_worker counts only what was saved
# --------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def make_worker(monkeypatch: pytest.MonkeyPatch, fake_redis: FakeRedis, tmp_path: Path) -> "MakeWorker":
    """The worker on a database that already holds the document ``old``."""

    def make(docs: list[Document]) -> WorkerHarness:
        worker = WorkerHarness(monkeypatch, fake_redis, tmp_path, docs)
        worker.database.add_documents([annotated_document("old", source="before")])
        return worker

    return make


type MakeWorker = Callable[[list[Document]], WorkerHarness]


def _files(*doc_ids: str) -> list[File]:
    return [File(content=f"content {i}", doc_id=d) for i, d in enumerate(doc_ids)]


@pytest.mark.anyio
async def test_ac2_ac3_worker_counts_existing_and_duplicate_ids_as_failed(make_worker: MakeWorker):
    docs = [_doc("a"), _doc("old"), _doc("c"), _doc("a", "again")]
    worker = make_worker(docs)

    assert await worker.run(_files("a", "old", "c", "a")) == (2, 2)

    assert worker.job_counts() == (2, 2)
    assert worker.database.document_ids() == ["a", "c", "old"]
    assert {source for doc_id, source, _id in worker.database.annotations() if doc_id == "old"} == {"before"}
    worker.assert_snapshot_written([docs[0], docs[2]])
    assert worker.topic_ids() == ["a", "c"]
    worker.publish.assert_awaited()
    assert worker.publish.await_args is not None
    assert worker.publish.await_args.kwargs["event_type"] == EventType.JOB_UPDATE
    assert worker.publish.await_args.kwargs["user_id"] == "u-owner"


@pytest.mark.anyio
async def test_ac2_worker_with_every_doc_rejected_sends_nothing_downstream_as_saved(make_worker: MakeWorker):
    worker = make_worker([_doc("old"), _doc("old")])

    assert await worker.run(_files("old", "old")) == (0, 2)

    assert worker.job_counts() == (0, 2)
    for call in worker.snapshot.call_args_list:
        assert all(len(arg) == 0 for arg in call.args if isinstance(arg, list))
    assert worker.topic_ids() == []


def _raise_redis_error(*_a: Any, **_kw: Any) -> Any:
    raise ConnectionError("redis unavailable")


@pytest.mark.anyio
@pytest.mark.parametrize("failing", ["snapshot", "topic", "publish"])
async def test_ac4_post_commit_failure_keeps_saved_docs_completed_and_logs(
    monkeypatch: pytest.MonkeyPatch, make_worker: MakeWorker, failing: str
):
    worker = make_worker([_doc("a"), _doc("old"), _doc("c")])
    match failing:
        case "snapshot":
            worker.snapshot.side_effect = _raise_redis_error
        case "publish":
            worker.publish.side_effect = _raise_redis_error
        case _:
            # Story 195: the topic tasks are sent in the step that finishes the batch.
            monkeypatch.setattr(job_queue.AnnotationQueue, "finish", _raise_redis_error)

    assert await worker.run(_files("a", "old", "c")) == (2, 1)

    assert worker.job_counts() == (2, 1)
    assert worker.database.document_ids() == ["a", "c", "old"]
    assert worker.error_logged()
    if failing != "topic":
        assert worker.topic_ids() == ["a", "c"]


@pytest.mark.anyio
@pytest.mark.parametrize("failing", ["documents", "counts"])
async def test_ac4_failure_before_commit_fails_the_whole_batch(
    monkeypatch: pytest.MonkeyPatch, make_worker: MakeWorker, failing: str
):
    """Story 195: the documents and the job's counts are committed together, so an error in either stores neither."""
    worker = make_worker([_doc("a"), _doc("b")])
    if failing == "documents":
        monkeypatch.setattr(annotation_app, "save_docs_to_db", AsyncMock(side_effect=RuntimeError("db down")))
    else:
        worker.database.refuse_completed_documents()

    assert await worker.run(_files("a", "b")) == (0, 2)

    assert worker.job_counts() == (0, 2)
    assert worker.database.document_ids() == ["old"]
    worker.snapshot.assert_not_called()
    assert worker.topic_ids() == []
    assert worker.error_logged()


# --------------------------------------------------------------------------------------------------------------------
# Review follow-ups (Phase 5): log safety, positional tracking, separated post-commit guards, extra edge cases
# --------------------------------------------------------------------------------------------------------------------


def _render_calls(mock_method: MagicMock) -> list[str]:
    """Render each ``logger.<level>(msg, *args)`` call the way ``logging`` would (``msg % args``)."""
    rendered: list[str] = []
    for call in mock_method.call_args_list:
        if not call.args:
            continue
        msg, *args = call.args
        rendered.append(str(msg) % tuple(args) if args else str(msg))
    return rendered


def _all_rendered(logger: MagicMock) -> list[str]:
    return [
        line
        for level in ("debug", "info", "warning", "error", "exception")
        for line in _render_calls(getattr(logger, level))
    ]


def _patch_logger(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    logger = MagicMock(name="logger")
    monkeypatch.setattr(annotation_app, "get_local_logger", lambda: logger)
    return logger


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 0x7F for ch in text)


@pytest.mark.anyio
async def test_ac2_rejected_id_warning_escapes_control_characters(monkeypatch: pytest.MonkeyPatch):
    """C1: user-supplied IDs with CR, LF or ANSI escapes can't forge log lines in the rejection warning."""
    logger = _patch_logger(monkeypatch)
    bad_ids = ["evil\nFAKE LOG ENTRY", "carriage\rreturn", "ansi\x1b[31mred"]
    docs = [_doc(i) for i in bad_ids] + [_doc("ok")]
    session = FakeSession(existing=set(bad_ids))

    result = await _save(docs, session)

    assert _ids(result.saved) == ["ok"]
    warnings = _render_calls(logger.warning)
    assert warnings, "rejected IDs must be logged as a warning"
    for line in _all_rendered(logger):
        assert not _has_control_chars(line), repr(line)
    joined = "\n".join(warnings)
    for warning in warnings:
        for raw in ("\n", "\r", "\x1b"):
            assert raw not in warning, repr(warning)
    # Each ID is still identifiable in escaped form.
    assert "evil\\nFAKE LOG ENTRY" in joined
    assert "carriage\\rreturn" in joined
    assert "ansi\\x1b[31mred" in joined


@pytest.mark.anyio
async def test_ac2_rejected_id_warning_is_capped_at_ten_ids_with_more_suffix(monkeypatch: pytest.MonkeyPatch):
    """C1: 50 rejected 255-char IDs log at most 10 of them plus ``(+40 more)``, keeping the line bounded."""
    logger = _patch_logger(monkeypatch)
    long_ids = [f"{i:03d}" + "x" * 252 for i in range(50)]
    assert all(len(i) == 255 for i in long_ids)
    docs = [_doc(i) for i in long_ids]
    session = FakeSession(existing=set(long_ids))

    result = await _save(docs, session)

    assert result.saved == []
    assert len(result.failed) == 50
    warnings = [w for w in _render_calls(logger.warning) if any(i in w for i in long_ids)]
    assert len(warnings) == 1, warnings
    warning = warnings[0]
    assert sum(1 for i in long_ids if i in warning) <= 10
    assert all(repr(i) in warning for i in long_ids[:10]), "the first 10 rejected IDs are the ones logged"
    assert "(+40 more)" in warning
    assert len(warning) < 4000
    # The total count is still reported.
    assert "50" in warning


@pytest.mark.anyio
async def test_ac2_rejected_id_warning_has_no_more_suffix_when_ten_or_fewer(monkeypatch: pytest.MonkeyPatch):
    """C1 boundary: exactly 10 rejected IDs are all logged with no ``more`` suffix."""
    logger = _patch_logger(monkeypatch)
    ids = [f"id-{i}" for i in range(10)]
    session = FakeSession(existing=set(ids))

    await _save([_doc(i) for i in ids], session)

    warnings = [w for w in _render_calls(logger.warning) if "id-0" in w]
    assert len(warnings) == 1
    assert all(repr(i) in warnings[0] for i in ids)
    assert "more)" not in warnings[0]


@pytest.mark.anyio
async def test_ac3_same_document_object_twice_saves_first_and_fails_second():
    """D1: rejection is tracked by position, so the same object passed twice is saved once and failed once."""
    doc = _doc("same")
    session = FakeSession()

    result = await _save([doc, doc], session)

    assert len(result.saved) == 1 and result.saved[0] is doc
    assert len(result.failed) == 1 and result.failed[0] is doc
    assert session.committed_ids == ["same"]


@pytest.mark.anyio
async def test_ac4_post_commit_publish_failure_is_logged_as_such(make_worker: MakeWorker):
    """D2(b): a ``publish_event`` failure logs its own message."""
    worker = make_worker([_doc("a"), _doc("b")])
    worker.publish.side_effect = _raise_redis_error

    await worker.run(_files("a", "b"))

    worker.publish.assert_awaited_once()
    errors = _render_calls(worker.logger.error) + _render_calls(worker.logger.exception)
    assert any("publish" in line.lower() for line in errors), errors


class _SecretLeakingSession(FakeSession):
    """The bulk flush raises an ``IntegrityError`` whose statement, params and driver message carry secrets."""

    SECRET = "hunter2-db-password"

    def __init__(self) -> None:
        super().__init__(racing={"race"})

    async def do_flush(self) -> None:
        try:
            await super().do_flush()
        except IntegrityError:
            raise IntegrityError(
                "INSERT INTO documents (id, title) VALUES (%(id)s, %(title)s)",
                {"id": "race", "password": self.SECRET},
                Exception(f"duplicate key; connection postgresql://lang3s:{self.SECRET}@db/lang3s"),
            ) from None


@pytest.mark.anyio
async def test_ac2_integrity_retry_logs_no_raw_sql_or_credentials(monkeypatch: pytest.MonkeyPatch):
    """T1b guard: the bulk-conflict retry path logs only the exception type, never SQL, params or credentials."""
    logger = _patch_logger(monkeypatch)
    docs = [_doc("a"), _doc("race"), _doc("c")]
    session = _SecretLeakingSession()

    result = await _save(docs, session)

    assert _ids(result.saved) == ["a", "c"]
    logger.exception.assert_not_called()
    for level in ("debug", "info", "warning", "error", "exception"):
        for call in getattr(logger, level).call_args_list:
            blob = " ".join(str(a) for a in (*call.args, *call.kwargs.values()))
            assert "INSERT INTO documents" not in blob, blob
            assert _SecretLeakingSession.SECRET not in blob, blob
    for line in _all_rendered(logger):
        assert "INSERT INTO documents" not in line
        assert _SecretLeakingSession.SECRET not in line


@pytest.mark.anyio
async def test_ac2_select_binds_exactly_the_unique_ids_in_input_order():
    """T3: the SELECT's IN parameter holds each unique batch ID once, in input order."""
    order = ["k", "d", "a", "z", "d", "m", "b", "a", "q", "c", "y"]
    unique = list(dict.fromkeys(order))
    session = FakeSession()

    await _save([_doc(i) for i in order], session)

    assert len(session.statements) == 1
    params = session.statements[0].compile().params
    list_values = [v for v in params.values() if isinstance(v, (list, tuple))]
    assert len(list_values) == 1, params
    assert list(list_values[0]) == unique


@pytest.mark.anyio
async def test_ac2_worker_counts_pipeline_skipped_files_as_completed(make_worker: MakeWorker):
    """T4 guard: 3 files, 2 documents produced, 1 rejected -> completed=2, failed=1."""
    worker = make_worker([_doc("a"), _doc("old")])

    assert await worker.run(_files("a", "old", "skipped")) == (2, 1)

    assert worker.job_counts() == (2, 1)
    assert worker.database.document_ids() == ["a", "old"]


@pytest.mark.anyio
async def test_ac2_race_path_where_every_candidate_conflicts_fails_all_and_commits_once():
    """T5 guard: every candidate conflicts on the one-by-one retry -> nothing saved, all failed, one commit."""
    docs = [_doc("a"), _doc("b")]
    session = FakeSession(racing={"a", "b"})

    result = await _save(docs, session)

    assert result.saved == []
    assert [id(d) for d in result.failed] == [id(d) for d in docs]
    assert session.commits == 1
    assert session.committed_ids == []
    assert session.begin_nested_calls == 2


def test_ac1_every_column_referencing_documents_id_is_255_chars():
    """T7: discover every FK to ``documents.id`` so a future referencing column can't be left at 22 chars."""
    import_models()
    referencing: dict[str, Any] = {}
    for table in Base.metadata.tables.values():
        for col in table.columns:
            if any(fk.target_fullname == "documents.id" for fk in col.foreign_keys):
                referencing[f"{table.name}.{col.name}"] = col
    assert {"texts.document_id", "text_annotations.document_id"} <= set(referencing), sorted(referencing)
    for name, col in referencing.items():
        assert getattr(col.type, "length", None) == 255, name
