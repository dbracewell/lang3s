import datetime
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import alembic.context
import alembic.op
import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.schema import CreateIndex

from lang3s.core import config
from lang3s.core.parallel.core import Event, JobCompleteEvent
from lang3s.core.schema import (
    MAX_ANNOTATE_FILES_PER_REQUEST,
    MAX_ANNOTATE_TOTAL_CHARS,
    File,
    Job,
    JobAnnotateRequest,
    JobCreateRequest,
    JobMessage,
    JobStatus,
    JobType,
    JobUpdateRequest,
)
from lang3s.nlp.ontology.core import Ontology, OntologyEntry
from lang3s.nlp.pipeline.ner import NamedEntityRecognition
from lang3s.nlp.schema import Document
from lang3s.services.apps import annotation as annotation_app
from lang3s.services.apps.main import global_coded_exception_handler
from lang3s.services.common.base_model import Base as CommonBase
from lang3s.services.common.deps import get_redis_client
from lang3s.services.common.event import EventType, publish_event
from lang3s.services.common.exceptions import (
    BadDataException,
    CodedException,
    TooManyRequestsException,
)
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.common.text_models import ANNOTATION_HNSW_INDEXES, TextAnnotationModel
from lang3s.services.domain.job.models import JobModel
from lang3s.services.domain.job.queue import redis_get_message_batch
from lang3s.services.domain.job.repository import JobRepository
from lang3s.services.domain.job.router import get_jobs_repository, jobs_router
from lang3s.services.domain.job.schemas import JobListQuery, JobListResponse

SERVICES_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = SERVICES_DIR / "alembic.ini"


class _NoopLock:
    """Stand-in for redis-py's async ``Lock``: story 059 holds the analytics lock around the snapshot publish."""

    async def acquire(self, *_a: Any, **_kw: Any) -> bool:
        return True

    async def release(self) -> None:
        return None

    async def __aenter__(self) -> "_NoopLock":
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False


def _make_job(
    *,
    job_id: int = 1,
    name: str = "Job 1",
    status: JobStatus = JobStatus.Waiting,
    type_: JobType = JobType.Annotation,
    user_id: str = "owner-1",
    total: int = 0,
    completed: int = 0,
    failed: int = 0,
    metadata_json: dict[str, Any] | None = None,
) -> Job:
    now = datetime.datetime(2026, 11, 23, 12, 0, tzinfo=datetime.timezone.utc)
    return Job(
        id=job_id,
        name=name,
        status=status,
        type_=type_,
        user_id=user_id,
        total=total,
        completed=completed,
        failed=failed,
        created_at=now,
        started_at=now if status != JobStatus.Waiting else None,
        completed_at=now if status.is_completed() else None,
        metadata_json=metadata_json or {},
    )


def _make_job_model(
    *,
    job_id: int = 1,
    name: str = "Job 1",
    status: JobStatus = JobStatus.Waiting,
    type_: JobType = JobType.Annotation,
    user_id: str = "owner-1",
    total: int = 0,
    completed: int = 0,
    failed: int = 0,
    metadata_json: dict[str, Any] | None = None,
) -> JobModel:
    now = datetime.datetime(2026, 11, 23, 12, 0, tzinfo=datetime.timezone.utc)
    return JobModel(
        id=job_id,
        name=name,
        status=status,
        type_=type_,
        user_id=user_id,
        total=total,
        completed=completed,
        failed=failed,
        metadata_json=metadata_json or {},
        created_at=now,
        updated_at=now,
        started_at=now if status != JobStatus.Waiting else None,
        completed_at=now if status.is_completed() else None,
    )


def _all_job_permissions() -> dict[str, list[str]]:
    return {"job": ["list", "get", "delete", "create"]}


# --------------------------------------------------------------------------------------------------------------------
# Model & Alembic migration
# --------------------------------------------------------------------------------------------------------------------


def test_job_model_base_repr_and_partial_unique_index():
    assert issubclass(JobModel, CommonBase)
    model = _make_job_model(job_id=42)
    assert repr(model) == "<JobModel id=42>"

    indexes = {idx.name: idx for idx in JobModel.__table__.indexes}  # type: ignore[attr-defined]
    assert "uq_jobs_single_running_annotation" in indexes
    idx = indexes["uq_jobs_single_running_annotation"]
    assert idx.unique is True
    ddl = str(CreateIndex(idx).compile(dialect=postgresql.dialect()))
    assert "CREATE UNIQUE INDEX uq_jobs_single_running_annotation ON jobs (type)" in ddl
    assert "WHERE type = 'Annotation' AND status = 'Running'" in ddl


def test_alembic_revision_0002_adds_jobs_table_cleanly(monkeypatch: pytest.MonkeyPatch):
    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
    # Story 032 adds 0003_widen_document_id on top, so 0002 is in the history rather than the head.
    assert "0002_add_jobs_table" in {r.revision for r in script.walk_revisions()}
    rev = script.get_revision("0002_add_jobs_table")
    assert rev is not None
    assert rev.down_revision == "0001_baseline"

    bind = MagicMock()
    bind.dialect = postgresql.dialect()
    monkeypatch.setattr(alembic.op, "get_bind", lambda: bind)
    monkeypatch.setattr(alembic.context, "is_offline_mode", lambda: False)

    jobs_table = CommonBase.metadata.tables["jobs"]
    create_mock = MagicMock()
    drop_mock = MagicMock()
    monkeypatch.setattr(jobs_table, "create", create_mock)
    monkeypatch.setattr(jobs_table, "drop", drop_mock)

    # When table does not exist, upgrade() creates it.
    monkeypatch.setattr(sa, "inspect", lambda _b: SimpleNamespace(has_table=lambda name: False))
    rev.module.upgrade()
    create_mock.assert_called_once_with(bind=bind, checkfirst=True)

    # When table already exists (e.g. fresh baseline), upgrade() is a no-op.
    create_mock.reset_mock()
    monkeypatch.setattr(sa, "inspect", lambda _b: SimpleNamespace(has_table=lambda name: name == "jobs"))
    rev.module.upgrade()
    create_mock.assert_not_called()

    # downgrade() drops table and both enums.
    enum_drops: list[str] = []
    monkeypatch.setattr(
        postgresql.ENUM,
        "drop",
        lambda self, *args, **kwargs: enum_drops.append(self.name),  # type: ignore[arg-type]
    )
    rev.module.downgrade()
    drop_mock.assert_called_once_with(bind=bind, checkfirst=True)
    assert set(enum_drops) == {"job_status_enum", "job_type_enum"}


# --------------------------------------------------------------------------------------------------------------------
# Schemas
# --------------------------------------------------------------------------------------------------------------------


def test_job_schemas_validation_and_bounds():
    assert set(JobCreateRequest.model_fields) == {"name", "type_", "metadata_json"}
    with pytest.raises(ValidationError):
        JobCreateRequest(name="", type_=JobType.Annotation)

    with pytest.raises(ValidationError):
        JobUpdateRequest(id=1, completed=-1)
    with pytest.raises(ValidationError):
        JobUpdateRequest(id=1, total=-5)
    with pytest.raises(ValidationError):
        JobUpdateRequest(id=1, failed=-2)

    with pytest.raises(ValidationError, match="Either files or complete=True"):
        JobAnnotateRequest(id=1, files=[], complete=False)

    too_many_files = [File(content="x") for _ in range(MAX_ANNOTATE_FILES_PER_REQUEST + 1)]
    with pytest.raises(ValidationError):
        JobAnnotateRequest(id=1, files=too_many_files)

    oversized_files = [File(content="a" * (MAX_ANNOTATE_TOTAL_CHARS + 1))]
    with pytest.raises(ValidationError, match="Total file content exceeds"):
        JobAnnotateRequest(id=1, files=oversized_files)

    valid = JobAnnotateRequest(id=1, files=[], complete=True)
    assert valid.complete is True


# --------------------------------------------------------------------------------------------------------------------
# JobRepository
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_repository_create_forces_waiting_and_zero_total():
    session = AsyncMock()
    session.add = MagicMock()

    def fake_add(model: JobModel) -> None:
        model.id = 7
        model.created_at = datetime.datetime(2026, 11, 23, 12, 0, tzinfo=datetime.timezone.utc)

    session.add.side_effect = fake_add

    repo = JobRepository(session)
    job = await repo.create(JobCreateRequest(name="My Job", type_=JobType.Annotation), user_id="u-1")

    assert job.status == JobStatus.Waiting
    assert job.total == 0
    assert job.completed == 0
    assert job.failed == 0
    assert job.started_at is None
    assert job.user_id == "u-1"
    session.commit.assert_awaited_once()
    session.refresh.assert_awaited_once()


@pytest.mark.anyio
async def test_repository_update_atomic_sql_commit_before_refresh_and_guards():
    session = AsyncMock()
    existing = _make_job_model(job_id=5, status=JobStatus.Running, completed=2)
    session.scalar.return_value = existing

    order: list[str] = []
    session.execute.side_effect = lambda *_a, **_kw: order.append("execute")
    session.commit.side_effect = lambda *_a, **_kw: order.append("commit")
    session.refresh.side_effect = lambda *_a, **_kw: order.append("refresh")

    repo = JobRepository(session)
    await repo.update(JobUpdateRequest(id=5, completed=3))

    assert order == ["execute", "commit", "refresh"]
    stmt = session.execute.call_args.args[0]
    compiled = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "jobs.completed + 3" in compiled

    # Reject transitioning out of a terminal status.
    completed_job = _make_job_model(job_id=6, status=JobStatus.Completed)
    session.scalar.return_value = completed_job
    with pytest.raises(BadDataException):
        await repo.update(JobUpdateRequest(id=6, status=JobStatus.Running))

    # Map IntegrityError to TooManyRequestsException.
    waiting_job = _make_job_model(job_id=7, status=JobStatus.Waiting)
    session.scalar.return_value = waiting_job
    session.execute.side_effect = IntegrityError("stmt", {}, Exception("duplicate key"))
    with pytest.raises(TooManyRequestsException):
        await repo.update(JobUpdateRequest(id=7, status=JobStatus.Running))
    session.rollback.assert_awaited_once()


@pytest.mark.anyio
async def test_repository_annotate_validates_type_status_concurrency_and_flushes_before_redis(
    monkeypatch: pytest.MonkeyPatch,
):
    drop_spy = MagicMock()
    monkeypatch.setattr("lang3s.services.common.db.drop_indexes", drop_spy)

    # Non-annotation job rejected.
    session = AsyncMock()
    session.scalar.return_value = _make_job_model(job_id=1, type_=JobType.Other)
    repo = JobRepository(session)
    with pytest.raises(BadDataException):
        await repo.annotate(JobAnnotateRequest(id=1, files=[File(content="hi")]))

    # Completed job rejected.
    session.scalar.return_value = _make_job_model(job_id=1, status=JobStatus.Completed)
    with pytest.raises(BadDataException):
        await repo.annotate(JobAnnotateRequest(id=1, files=[File(content="hi")]))

    # Concurrent running annotation job rejected.
    session.scalar.side_effect = [_make_job_model(job_id=1, status=JobStatus.Waiting), 99]
    with pytest.raises(TooManyRequestsException):
        await repo.annotate(JobAnnotateRequest(id=1, files=[File(content="hi")]))

    # Happy path: flushes DB before enqueue_many, appends Completed when complete=True, never drops indexes.
    session = AsyncMock()
    job_model = _make_job_model(job_id=2, status=JobStatus.Waiting)
    session.scalar.side_effect = [job_model, None]
    events: list[str] = []
    session.execute.side_effect = lambda *_a, **_kw: events.append("execute")
    session.flush.side_effect = lambda *_a, **_kw: events.append("flush")
    session.commit.side_effect = lambda *_a, **_kw: events.append("commit")
    session.refresh.side_effect = lambda *_a, **_kw: events.append("refresh")

    redis = AsyncMock()
    redis.enqueue_many.side_effect = lambda *_a, **_kw: events.append("enqueue_many")

    repo = JobRepository(session)
    await repo.annotate(
        JobAnnotateRequest(id=2, files=[File(content="doc 1"), File(content="doc 2")], complete=True),
        redis_client=redis,
    )

    assert events == ["execute", "flush", "enqueue_many", "commit", "refresh"]
    drop_spy.assert_not_called()
    queue_name, messages = redis.enqueue_many.call_args.args
    assert queue_name == config.annotation_queue_name
    assert len(messages) == 3
    assert messages[0].content["content"] == "doc 1"
    assert messages[1].content["content"] == "doc 2"
    assert messages[2].status == JobStatus.Completed

    # Redis failure rolls back DB transaction.
    session = AsyncMock()
    session.scalar.side_effect = [_make_job_model(job_id=3, status=JobStatus.Waiting), None]
    redis_fail = AsyncMock()
    redis_fail.enqueue_many.side_effect = RuntimeError("redis down")
    repo = JobRepository(session)
    with pytest.raises(RuntimeError, match="redis down"):
        await repo.annotate(
            JobAnnotateRequest(id=3, files=[File(content="doc")]),
            redis_client=redis_fail,
        )
    session.rollback.assert_awaited_once()


@pytest.mark.anyio
async def test_repository_list_jobs_and_delete():
    session = AsyncMock()
    scalars_result = MagicMock()
    scalars_result.all.return_value = [_make_job_model(job_id=10, user_id="u-1")]
    session.scalars.return_value = scalars_result

    session.scalar.return_value = 21

    repo = JobRepository(session)
    # Story 094: list_jobs takes a JobListQuery (cursor/limit paging) and returns a paginated response.
    res = await repo.list_jobs(JobListQuery(cursor=3, limit=10), user_id="u-1")
    assert len(res.items) == 1
    assert (res.total, res.total_pages, res.next_cursor, res.previous_cursor) == (21, 3, None, 2)
    stmt = session.scalars.call_args.args[0]
    compiled = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "WHERE jobs.user_id = 'u-1'" in compiled
    assert "ORDER BY jobs.id DESC" in compiled
    assert "LIMIT 10" in compiled
    assert "OFFSET 20" in compiled

    job_row = _make_job_model(job_id=11, user_id="u-1")
    session.get.return_value = job_row
    deleted = await repo.delete(11)
    assert deleted.id == 11
    session.delete.assert_awaited_once_with(job_row)
    session.commit.assert_awaited_once()


# --------------------------------------------------------------------------------------------------------------------
# jobs_router (FastAPI TestClient)
# --------------------------------------------------------------------------------------------------------------------


def _build_test_client(
    user: AuthedUser,
    repo: AsyncMock,
    redis: AsyncMock,
) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def coded_handler(request: Any, exc: CodedException) -> Any:
        return await global_coded_exception_handler(request, exc)

    app.include_router(jobs_router)
    app.dependency_overrides[require_auth] = lambda: user
    app.dependency_overrides[get_jobs_repository] = lambda: repo
    app.dependency_overrides[get_redis_client] = lambda: redis
    return TestClient(app)


def test_router_returns_403_when_missing_permissions():
    no_perms = AuthedUser(user_id="u-1", role="user", permissions={})
    repo = AsyncMock()
    redis = AsyncMock()
    client = _build_test_client(no_perms, repo, redis)

    assert client.get("/job/id/1").status_code == 403
    assert client.get("/job/running/annotation").status_code == 403
    assert client.delete("/job/id/1").status_code == 403
    assert client.get("/job").status_code == 403
    assert client.post("/job", json={"name": "j", "type_": "annotation"}).status_code == 403
    assert client.put("/job", json={"id": 1}).status_code == 403
    assert client.post("/job/annotate", json={"id": 1, "complete": True}).status_code == 403


def test_router_running_count_uses_job_list_not_ontology_edit():
    repo = AsyncMock()
    repo.get_running_count.return_value = 1
    redis = AsyncMock()

    data_loader = AuthedUser(user_id="dl", role="dataLoader", permissions={"job": ["list"]})
    assert _build_test_client(data_loader, repo, redis).get("/job/running/annotation").status_code == 200

    ontology_only = AuthedUser(user_id="ont", role="modeller", permissions={"ontology": ["edit"]})
    assert _build_test_client(ontology_only, repo, redis).get("/job/running/annotation").status_code == 403


def test_router_ownership_and_empty_system_key_regression(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "system_key", SecretStr(""))
    other_job = _make_job(job_id=1, user_id="victim")
    repo = AsyncMock()
    repo.get.return_value = other_job
    redis = AsyncMock()

    # Regression: user with role="" when config.system_key is an empty secret must still get 403.
    empty_role_user = AuthedUser(user_id="attacker", role="", permissions=_all_job_permissions())
    client = _build_test_client(empty_role_user, repo, redis)

    assert client.get("/job/id/1").status_code == 403
    assert client.delete("/job/id/1").status_code == 403
    assert client.put("/job", json={"id": 1, "status": "cancelled"}).status_code == 403
    assert client.post("/job/annotate", json={"id": 1, "complete": True}).status_code == 403
    repo.delete.assert_not_awaited()
    repo.update.assert_not_awaited()
    repo.annotate.assert_not_awaited()


def test_router_list_scoping_create_201_update_guards_429_and_event_user_id():
    owner = AuthedUser(user_id="owner-1", role="dataLoader", permissions=_all_job_permissions())
    admin = AuthedUser(user_id="admin-1", role="admin", permissions=_all_job_permissions())
    redis = AsyncMock()
    redis.publish_message = AsyncMock(return_value=1)

    # list_jobs scoping and pagination forwarding (story 094: cursor/limit JobListQuery)
    repo = AsyncMock()
    repo.list_jobs.return_value = JobListResponse(items=[])
    assert _build_test_client(owner, repo, redis).get("/job?cursor=3&limit=15").status_code == 200
    repo.list_jobs.assert_awaited_with(JobListQuery(cursor=3, limit=15), user_id="owner-1")

    repo.list_jobs.reset_mock()
    assert _build_test_client(admin, repo, redis).get("/job").status_code == 200
    repo.list_jobs.assert_awaited_with(JobListQuery(), user_id=None)

    # POST /job returns 201
    created = _make_job(job_id=3, user_id="owner-1")
    repo.create.return_value = created
    resp = _build_test_client(owner, repo, redis).post("/job", json={"name": "New", "type_": "annotation"})
    assert resp.status_code == 201

    # PUT /job non-admin cannot forge progress or non-Cancelled status on Annotation jobs
    running_ann = _make_job(job_id=4, user_id="owner-1", type_=JobType.Annotation, status=JobStatus.Running)
    repo.get.return_value = running_ann
    owner_client = _build_test_client(owner, repo, redis)
    assert owner_client.put("/job", json={"id": 4, "completed": 5}).status_code == 403
    assert owner_client.put("/job", json={"id": 4, "status": "completed"}).status_code == 403
    repo.update.return_value = _make_job(job_id=4, user_id="owner-1", status=JobStatus.Cancelled)
    assert owner_client.put("/job", json={"id": 4, "status": "cancelled"}).status_code == 200

    # POST /job/annotate maps TooManyRequestsException -> 429
    repo.annotate.side_effect = TooManyRequestsException()
    assert owner_client.post("/job/annotate", json={"id": 4, "complete": True}).status_code == 429
    repo.annotate.side_effect = None

    # Admin actions publish JOB_UPDATE with job.user_id (the owner), not admin-1
    owner_job = _make_job(job_id=9, user_id="owner-1")
    repo.get.return_value = owner_job
    repo.delete.return_value = owner_job
    repo.update.return_value = owner_job
    repo.annotate.return_value = owner_job
    admin_client = _build_test_client(admin, repo, redis)

    redis.publish_message.reset_mock()
    assert admin_client.delete("/job/id/9").status_code == 200
    assert redis.publish_message.call_args.args[1]["userId"] == "owner-1"

    redis.publish_message.reset_mock()
    assert admin_client.put("/job", json={"id": 9, "completed": 1}).status_code == 200
    assert redis.publish_message.call_args.args[1]["userId"] == "owner-1"

    redis.publish_message.reset_mock()
    assert admin_client.post("/job/annotate", json={"id": 9, "complete": True}).status_code == 200
    assert redis.publish_message.call_args.args[1]["userId"] == "owner-1"


# --------------------------------------------------------------------------------------------------------------------
# Queue batching & Event publishing
# --------------------------------------------------------------------------------------------------------------------


def test_redis_get_message_batch_splits_jobs_stops_on_complete_and_skips_malformed():
    fake_client = MagicMock()
    fake_client.dequeue.side_effect = [
        {"job_id": 1, "content": {"content": "doc1"}, "status": "running"},
        {"bad": "payload"},
        {"job_id": 1, "content": {"content": "doc2"}, "status": "running"},
        {"job_id": 2, "content": {"content": "other"}, "status": "running"},
    ]

    batch, completed = redis_get_message_batch("q", batch_size=10, batch_timeout=5.0, redis_client=fake_client)
    assert len(batch) == 2
    assert [m.job_id for m in batch] == [1, 1]
    assert completed is None
    fake_client.requeue_front.assert_called_once_with(
        "q", [{"job_id": 2, "content": {"content": "other"}, "status": "running"}]
    )

    # Stops immediately at completion marker without popping subsequent jobs.
    fake_client.reset_mock()
    fake_client.dequeue.side_effect = [
        {"job_id": 1, "content": {"content": "doc1"}, "status": "running"},
        {"job_id": 1, "content": {}, "status": "completed"},
        {"job_id": 2, "content": {"content": "never-popped"}, "status": "running"},
    ]
    batch, completed = redis_get_message_batch("q", batch_size=10, batch_timeout=5.0, redis_client=fake_client)
    assert len(batch) == 1
    assert completed is not None and completed.job_id == 1 and completed.status == JobStatus.Completed
    assert fake_client.dequeue.call_count == 2


@pytest.mark.anyio
async def test_publish_event_uses_configured_events_channel(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "events_channel", "custom-events-channel")
    injected = AsyncMock()
    injected.publish_message.return_value = 3

    res = await publish_event(EventType.JOB_UPDATE, user_id="u-1", payload={"id": 1}, client=injected)
    assert res == 3
    injected.publish_message.assert_awaited_once_with(
        "custom-events-channel",
        {"type": "job:update", "userId": "u-1", "payload": {"id": 1}},
    )

    created = AsyncMock()
    created.publish_message.return_value = 2

    class FakeRedisCtx:
        async def __aenter__(self) -> AsyncMock:
            return created

        async def __aexit__(self, *_exc: object) -> bool:
            return False

    monkeypatch.setattr("lang3s.services.common.event.RedisAsyncClient", FakeRedisCtx)
    res2 = await publish_event(EventType.AGENT_UPDATE, user_id="u-2", payload={"ok": True})
    assert res2 == 2
    created.publish_message.assert_awaited_once_with(
        "custom-events-channel",
        {"type": "agent:update", "userId": "u-2", "payload": {"ok": True}},
    )


# --------------------------------------------------------------------------------------------------------------------
# Annotation worker
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_annotation_worker_flattens_pipeline_batches_and_handles_empty_topic_sentences(
    monkeypatch: pytest.MonkeyPatch,
):
    doc1 = Document.create_text_document(document_id="d1", document_title="D1", text_content="Hello world.")
    doc2 = Document.create_text_document(document_id="d2", document_title="D2", text_content="Stopwords only.")

    # send_to_topic_model skips documents with no non-stopword sentence embeddings without raising ValueError.
    enqueued_topics: list[Any] = []

    class FakeTopicRedis:
        async def __aenter__(self) -> "FakeTopicRedis":
            return self

        async def __aexit__(self, *_exc: object) -> bool:
            return False

        async def enqueue_many(self, queue_name: str, items: list[Any]) -> int:
            enqueued_topics.append((queue_name, items))
            return len(items)

    monkeypatch.setattr(annotation_app, "RedisAsyncClient", FakeTopicRedis)
    await annotation_app.send_to_topic_model([doc1, doc2])
    assert enqueued_topics == []

    # Pipeline yields list[list[Document]] batches; annotation_worker flattens them.
    def fake_pipeline(files: list[File], **kwargs: Any) -> Any:
        assert kwargs["tasks"] == {"ner", "coref"}
        yield [doc1]
        yield [doc2]

    monkeypatch.setattr(annotation_app, "pipeline", fake_pipeline)
    # Story 032: save_docs_to_db returns a SaveResult; the worker forwards only .saved downstream.
    save_mock = AsyncMock(return_value=SimpleNamespace(saved=[doc1, doc2], failed=[]))
    snapshot_mock = MagicMock(name="write_batch_snapshot")
    topic_mock = AsyncMock()
    publish_mock = AsyncMock(return_value=1)
    monkeypatch.setattr(annotation_app, "save_docs_to_db", save_mock)
    monkeypatch.setattr(annotation_app, "write_batch_snapshot", snapshot_mock)
    monkeypatch.setattr(annotation_app, "send_to_topic_model", topic_mock)
    monkeypatch.setattr(annotation_app, "publish_event", publish_mock)
    monkeypatch.setattr(annotation_app, "record_job_document_ids", AsyncMock())

    fake_session = AsyncMock()

    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> Any:
        yield fake_session

    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)

    job_initial = _make_job(job_id=10, user_id="u-owner", metadata_json={"tasks": ["ner", "coref"]})
    job_updated = _make_job(job_id=10, user_id="u-owner", completed=2, status=JobStatus.Running)
    repo_mock = AsyncMock()
    repo_mock.get.return_value = job_initial
    repo_mock.update.return_value = job_updated
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo_mock)

    result = await annotation_app.annotation_worker(
        Event(payload=annotation_app.AnnotationTask(job_id=10, files=[File(content="a"), File(content="b")]))
    )

    assert result.payload is not None
    assert result.payload.completed == 2
    assert result.payload.failed == 0
    save_mock.assert_awaited_once_with([doc1, doc2], fake_session)
    # Story 050 AC2: the saved docs are written to a Parquet snapshot under analytics_data_dir.
    snapshot_mock.assert_called_once_with(config.analytics_data_dir, 10, [doc1, doc2])
    topic_mock.assert_awaited_once_with([doc1, doc2])
    publish_mock.assert_awaited_once_with(
        event_type=EventType.JOB_UPDATE,
        user_id="u-owner",
        payload=job_updated.model_dump(mode="json"),
    )


@pytest.mark.anyio
async def test_annotation_worker_error_handler_rolls_back_and_redacts_sqlalchemy_errors(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
):
    secret_url = "postgresql://admin:Sup3rSecretPass@db.internal:5432/prod"
    doc = Document.create_text_document(document_id="d1", document_title="D1", text_content="Hello")
    monkeypatch.setattr(annotation_app, "pipeline", lambda files, **kw: iter([[doc]]))

    events: list[str] = []
    fake_session = AsyncMock()
    fake_session.rollback.side_effect = lambda: events.append("rollback")

    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> Any:
        yield fake_session

    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    monkeypatch.setattr(
        annotation_app,
        "save_docs_to_db",
        AsyncMock(side_effect=OperationalError("SELECT 1", {}, Exception(secret_url))),
    )
    publish_mock = AsyncMock(return_value=1)
    monkeypatch.setattr(annotation_app, "publish_event", publish_mock)

    repo_mock = AsyncMock()
    repo_mock.get.return_value = _make_job(job_id=12, user_id="u-1")
    repo_mock.update.side_effect = lambda req: (
        events.append("update") or _make_job(job_id=12, user_id="u-1", failed=req.failed)
    )
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo_mock)

    with caplog.at_level(logging.DEBUG):
        res = await annotation_app.annotation_worker(
            Event(payload=annotation_app.AnnotationTask(job_id=12, files=[File(content="x")]))
        )

    assert res.payload is not None and res.payload.failed == 1
    assert events == ["rollback", "update"]
    captured = capsys.readouterr()
    assert secret_url not in caplog.text + captured.out + captured.err
    assert "Sup3rSecretPass" not in caplog.text + captured.out + captured.err

    # Also safe when repo.get raises unexpected error before job is assigned (job is None).
    repo_mock.reset_mock()
    repo_mock.get.side_effect = RuntimeError("unexpected db failure")
    res2 = await annotation_app.annotation_worker(
        Event(payload=annotation_app.AnnotationTask(job_id=12, files=[File(content="x")]))
    )
    assert res2.payload is not None and res2.payload.failed == 1
    repo_mock.update.assert_not_awaited()


@pytest.mark.anyio
async def test_on_annotation_job_complete_subscribes_before_enqueue_and_no_magic_20(
    monkeypatch: pytest.MonkeyPatch,
):
    call_order: list[str] = []
    update_requests: list[JobUpdateRequest] = []
    create_indexes_mock = AsyncMock(side_effect=lambda *_a: call_order.append("create_indexes"))
    monkeypatch.setattr(annotation_app, "create_indexes", create_indexes_mock)

    class FakePubSub:
        def __init__(self, msg_uid: str) -> None:
            self._msg_uid = msg_uid

        async def get_message(self, **_kw: Any) -> dict[str, Any]:
            call_order.append("get_message")
            return {"type": "message", "data": json.dumps(self._msg_uid).encode("utf-8")}

        async def unsubscribe(self, *_a: Any) -> None:
            call_order.append("unsubscribe")

        async def aclose(self) -> None:
            call_order.append("aclose")

    class FakeRedis:
        def __init__(self) -> None:
            self._uid = "fixed-uid-123"

        async def __aenter__(self) -> "FakeRedis":
            return self

        async def __aexit__(self, *_exc: object) -> bool:
            return False

        async def subscribe(self, channel: str) -> FakePubSub:
            call_order.append(f"subscribe:{channel}")
            return FakePubSub(self._uid)

        def lock(self, *_a: Any, **_kw: Any) -> _NoopLock:
            return _NoopLock()

        async def enqueue(self, queue_name: str, item: Any) -> int:
            call_order.append(f"enqueue:{queue_name}")
            return 1

    monkeypatch.setattr(annotation_app, "RedisAsyncClient", FakeRedis)
    monkeypatch.setattr(annotation_app.uuid, "uuid4", lambda: SimpleNamespace(hex="fixed-uid-123"))

    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> Any:
        yield AsyncMock()

    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    completed_job = _make_job(job_id=55, user_id="u-owner", status=JobStatus.Completed, total=5, completed=5)
    repo_mock = AsyncMock()
    repo_mock.update.side_effect = lambda req: update_requests.append(req) or completed_job
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo_mock)
    publish_mock = AsyncMock(return_value=1)
    monkeypatch.setattr(annotation_app, "publish_event", publish_mock)
    publish_snapshot_mock = MagicMock(name="publish_job_snapshot", side_effect=lambda *_a: call_order.append("publish"))
    monkeypatch.setattr(annotation_app, "publish_job_snapshot", publish_snapshot_mock)
    # Story 078: keep the post-finalize topics write away from the real analytics data directory.
    monkeypatch.setattr(annotation_app, "_publish_topics_snapshot", AsyncMock(), raising=False)

    await annotation_app.on_annotation_job_complete(JobCompleteEvent(job_id=55))

    create_indexes_mock.assert_awaited_once_with(TextAnnotationModel, list(ANNOTATION_HNSW_INDEXES))
    # Story 050 AC3/AC4: the job's staged Parquet files are published; nothing goes to the analytics queue.
    publish_snapshot_mock.assert_called_once_with(config.analytics_data_dir, 55)
    assert f"enqueue:{config.analytics_update_queue_name}" not in call_order
    assert call_order.index(f"subscribe:{config.topic_model_finished_channel}") < call_order.index(
        f"enqueue:{config.topic_model_queue_name}"
    )
    assert "unsubscribe" in call_order and "aclose" in call_order
    assert len(update_requests) == 1
    assert update_requests[0].status == JobStatus.Completed
    assert update_requests[0].total == 0
    assert update_requests[0].completed == 0
    publish_mock.assert_awaited_once_with(
        event_type=EventType.JOB_UPDATE,
        user_id="u-owner",
        payload=completed_job.model_dump(mode="json"),
    )

    # Timeout path exits cleanly without hanging.
    monkeypatch.setattr(config, "topic_model_finalize_timeout", 0.0)
    await annotation_app.on_annotation_job_complete(JobCompleteEvent(job_id=56))


# --------------------------------------------------------------------------------------------------------------------
# Story 050: Parquet snapshots replace the analytics_update_queue
# --------------------------------------------------------------------------------------------------------------------


class _RecordingRedis:
    """Fake ``RedisAsyncClient`` that records every queue name it is asked to enqueue on."""

    enqueued: list[str] = []

    def __init__(self) -> None:
        self._uid = "fixed-uid-050"

    async def __aenter__(self) -> "_RecordingRedis":
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    async def enqueue(self, queue_name: str, item: Any) -> int:
        _RecordingRedis.enqueued.append(queue_name)
        return 1

    async def enqueue_many(self, queue_name: str, items: list[Any]) -> int:
        _RecordingRedis.enqueued.append(queue_name)
        return len(items)

    def lock(self, *_a: Any, **_kw: Any) -> _NoopLock:
        return _NoopLock()

    async def subscribe(self, channel: str) -> Any:
        uid = self._uid

        class _PubSub:
            async def get_message(self, **_kw: Any) -> dict[str, Any]:
                return {"type": "message", "data": json.dumps(uid).encode("utf-8")}

            async def unsubscribe(self, *_a: Any) -> None:
                return None

            async def aclose(self) -> None:
                return None

        return _PubSub()


def test_ac3_send_annotations_to_analytics_db_is_removed():
    assert not hasattr(annotation_app, "send_annotations_to_analytics_db")


@pytest.mark.anyio
async def test_ac3_annotation_worker_never_enqueues_on_analytics_update_queue(monkeypatch: pytest.MonkeyPatch):
    doc = Document.create_text_document(document_id="d1", document_title="D1", text_content="Hello world.")
    doc.text.add_annotation(
        start=0, end=1, type_="entity", value="GREETING", content="Hello", source="test", sentence_index=0
    )
    _RecordingRedis.enqueued = []
    monkeypatch.setattr(annotation_app, "RedisAsyncClient", _RecordingRedis)
    monkeypatch.setattr(annotation_app, "pipeline", lambda files, **_kw: iter([[doc]]))
    monkeypatch.setattr(
        annotation_app, "save_docs_to_db", AsyncMock(return_value=SimpleNamespace(saved=[doc], failed=[]))
    )
    snapshot_mock = MagicMock(name="write_batch_snapshot")
    monkeypatch.setattr(annotation_app, "write_batch_snapshot", snapshot_mock)
    monkeypatch.setattr(annotation_app, "publish_event", AsyncMock(return_value=1))
    monkeypatch.setattr(annotation_app, "record_job_document_ids", AsyncMock())

    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> Any:
        yield AsyncMock()

    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    repo_mock = AsyncMock()
    repo_mock.get.return_value = _make_job(job_id=42, user_id="u-owner", status=JobStatus.Running)
    repo_mock.update.return_value = _make_job(job_id=42, user_id="u-owner", completed=1, status=JobStatus.Running)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo_mock)

    result = await annotation_app.annotation_worker(
        Event(payload=annotation_app.AnnotationTask(job_id=42, files=[File(content="Hello world.", doc_id="d1")]))
    )

    assert result.payload is not None and result.payload.completed == 1
    snapshot_mock.assert_called_once_with(config.analytics_data_dir, 42, [doc])
    assert config.analytics_update_queue_name not in _RecordingRedis.enqueued


def _patch_job_complete(monkeypatch: pytest.MonkeyPatch, job_id: int) -> tuple[list[JobUpdateRequest], AsyncMock]:
    update_requests: list[JobUpdateRequest] = []
    _RecordingRedis.enqueued = []
    monkeypatch.setattr(annotation_app, "RedisAsyncClient", _RecordingRedis)
    monkeypatch.setattr(annotation_app.uuid, "uuid4", lambda: SimpleNamespace(hex="fixed-uid-050"))
    monkeypatch.setattr(annotation_app, "create_indexes", AsyncMock())
    # Story 078: keep the post-finalize topics write away from the real analytics data directory.
    monkeypatch.setattr(annotation_app, "_publish_topics_snapshot", AsyncMock(), raising=False)

    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> Any:
        yield AsyncMock()

    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    completed_job = _make_job(job_id=job_id, user_id="u-owner", status=JobStatus.Completed, total=3, completed=3)
    repo_mock = AsyncMock()
    repo_mock.update.side_effect = lambda req: update_requests.append(req) or completed_job
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo_mock)
    publish_mock = AsyncMock(return_value=1)
    monkeypatch.setattr(annotation_app, "publish_event", publish_mock)
    return update_requests, publish_mock


@pytest.mark.anyio
async def test_ac3_ac4_on_annotation_job_complete_publishes_snapshot_and_enqueues_nothing_for_analytics(
    monkeypatch: pytest.MonkeyPatch,
):
    update_requests, publish_mock = _patch_job_complete(monkeypatch, job_id=42)
    publish_snapshot_mock = MagicMock(name="publish_job_snapshot", return_value=None)
    monkeypatch.setattr(annotation_app, "publish_job_snapshot", publish_snapshot_mock)

    await annotation_app.on_annotation_job_complete(JobCompleteEvent(job_id=42))

    publish_snapshot_mock.assert_called_once_with(config.analytics_data_dir, 42)
    assert config.analytics_update_queue_name not in _RecordingRedis.enqueued
    assert [r.status for r in update_requests] == [JobStatus.Completed]
    publish_mock.assert_awaited_once()


@pytest.mark.anyio
async def test_ac6_publish_snapshot_failure_is_logged_and_job_still_completes(monkeypatch: pytest.MonkeyPatch):
    update_requests, publish_mock = _patch_job_complete(monkeypatch, job_id=43)
    publish_snapshot_mock = MagicMock(name="publish_job_snapshot", side_effect=OSError("disk full"))
    monkeypatch.setattr(annotation_app, "publish_job_snapshot", publish_snapshot_mock)
    logger = MagicMock(name="logger")
    monkeypatch.setattr(annotation_app, "get_local_logger", lambda: logger)

    await annotation_app.on_annotation_job_complete(JobCompleteEvent(job_id=43))

    publish_snapshot_mock.assert_called_once_with(config.analytics_data_dir, 43)
    assert logger.error.called or logger.exception.called
    assert len(update_requests) == 1
    assert update_requests[0].id == 43
    assert update_requests[0].status == JobStatus.Completed
    assert publish_mock.await_args is not None
    assert publish_mock.await_args.kwargs["event_type"] == EventType.JOB_UPDATE
    assert config.analytics_update_queue_name not in _RecordingRedis.enqueued


@pytest.mark.anyio
async def test_ac6_worker_snapshot_failure_keeps_docs_saved_and_completed(monkeypatch: pytest.MonkeyPatch):
    doc = Document.create_text_document(document_id="d1", document_title="D1", text_content="Hello world.")
    fake_session = AsyncMock()
    monkeypatch.setattr(annotation_app, "pipeline", lambda files, **_kw: iter([[doc]]))
    monkeypatch.setattr(
        annotation_app, "save_docs_to_db", AsyncMock(return_value=SimpleNamespace(saved=[doc], failed=[]))
    )
    monkeypatch.setattr(annotation_app, "write_batch_snapshot", MagicMock(side_effect=OSError("disk full")))
    topic_mock = AsyncMock()
    monkeypatch.setattr(annotation_app, "send_to_topic_model", topic_mock)
    publish_mock = AsyncMock(return_value=1)
    monkeypatch.setattr(annotation_app, "publish_event", publish_mock)
    monkeypatch.setattr(annotation_app, "record_job_document_ids", AsyncMock())
    logger = MagicMock(name="logger")
    monkeypatch.setattr(annotation_app, "get_local_logger", lambda: logger)

    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> Any:
        yield fake_session

    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    repo_mock = AsyncMock()
    repo_mock.get.return_value = _make_job(job_id=44, user_id="u-owner", status=JobStatus.Running)
    repo_mock.update.return_value = _make_job(job_id=44, user_id="u-owner", completed=1, status=JobStatus.Running)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo_mock)

    result = await annotation_app.annotation_worker(
        Event(payload=annotation_app.AnnotationTask(job_id=44, files=[File(content="Hello world.", doc_id="d1")]))
    )

    assert result.payload is not None
    assert (result.payload.completed, result.payload.failed) == (1, 0)
    fake_session.rollback.assert_not_awaited()
    assert logger.error.called or logger.exception.called
    topic_mock.assert_awaited_once_with([doc])
    repo_mock.update.assert_awaited_once()
    assert repo_mock.update.await_args is not None
    assert repo_mock.update.await_args.args[0].completed == 1
    assert repo_mock.update.await_args.args[0].failed == 0
    publish_mock.assert_awaited_once()


def test_poll_redis_drops_indexes_once_per_job_and_decodes_pubsub(monkeypatch: pytest.MonkeyPatch):
    assert annotation_app._decode_pubsub_data(b"update") == "update"  # pyright: ignore[reportPrivateUsage]
    assert annotation_app._decode_pubsub_data(b'"update"') == "update"  # pyright: ignore[reportPrivateUsage]
    assert annotation_app._decode_pubsub_data(b'"abc123"') == "abc123"  # pyright: ignore[reportPrivateUsage]

    class FakeShutdown:
        def __init__(self) -> None:
            self.calls = 0

        def is_set(self) -> bool:
            self.calls += 1
            return self.calls > 4

    batches = iter(
        [
            ([JobMessage(job_id=7, content={"content": "doc1"})], None),
            (
                [JobMessage(job_id=7, content={"content": "doc2"})],
                JobMessage(job_id=7, status=JobStatus.Completed),
            ),
        ]
    )
    drop_calls: list[tuple[Any, list[str]]] = []
    sleep_calls: list[float] = []

    class FakeRedisCtx:
        def __enter__(self) -> MagicMock:
            return MagicMock()

        def __exit__(self, *_exc: object) -> bool:
            return False

    async def fake_drop(table: Any, indexes: list[str]) -> None:
        drop_calls.append((table, indexes))

    monkeypatch.setattr(annotation_app, "RedisClient", FakeRedisCtx)
    monkeypatch.setattr(annotation_app, "redis_get_message_batch", lambda *_a, **_kw: next(batches))
    monkeypatch.setattr(annotation_app, "drop_indexes", fake_drop)
    monkeypatch.setattr(annotation_app.time, "sleep", lambda s: sleep_calls.append(s))

    # The poller looks up each batch's job before dispatching; keep it Running so nothing touches a real database.
    @asynccontextmanager
    async def fake_db_ctx(*_a: Any, **_kw: Any) -> Any:
        yield AsyncMock()

    repo_mock = AsyncMock()
    repo_mock.get.return_value = _make_job(job_id=7, status=JobStatus.Running)
    monkeypatch.setattr(annotation_app, "async_db_session", fake_db_ctx)
    monkeypatch.setattr(annotation_app, "JobRepository", lambda _s: repo_mock)

    queue = MagicMock()
    annotation_app.poll_redis(FakeShutdown(), queue, batch_size=10)  # type: ignore[arg-type]

    assert repo_mock.get.await_count >= 1
    assert all(c.args == (7,) for c in repo_mock.get.await_args_list)
    assert len(drop_calls) == 1
    assert drop_calls[0] == (TextAnnotationModel, list(ANNOTATION_HNSW_INDEXES))
    assert queue.put.call_count == 2
    queue.job_complete.assert_called_once_with(7)
    assert sleep_calls == []


# --------------------------------------------------------------------------------------------------------------------
# NER thread safety
# --------------------------------------------------------------------------------------------------------------------


def test_ner_refresh_and_predict_hold_instance_lock(monkeypatch: pytest.MonkeyPatch):
    class TrackingLock:
        def __init__(self) -> None:
            self.held = False
            self.entries = 0

        def __enter__(self) -> "TrackingLock":
            assert not self.held
            self.held = True
            self.entries += 1
            return self

        def __exit__(self, *_exc: object) -> None:
            self.held = False

    lock = TrackingLock()
    leaf = OntologyEntry(id=2, name="Person", description="Person", path="ALL.Entity.Person")
    entity_root = OntologyEntry(id=1, name="Entity", description="Entity", path="ALL.Entity", children=[leaf])
    root = OntologyEntry(id=0, name="ALL", description="Root", path="ALL", children=[entity_root])
    ontology = Ontology(root=root)

    monkeypatch.setattr("lang3s.nlp.pipeline.ner.get_ontology", lambda: ontology)

    def fake_encode(labels: list[str], batch_size: int) -> list[list[float]]:
        assert lock.held is True
        return [[0.5] for _ in labels]

    def fake_predict(chunks: list[str], embeds: Any, labels: list[str], threshold: float) -> list[list[dict[str, Any]]]:
        assert lock.held is True
        return [[] for _ in chunks]

    ner = NamedEntityRecognition.__new__(NamedEntityRecognition)
    ner._label_lock = lock  # type: ignore[assignment]  # pyright: ignore[reportPrivateUsage]
    ner._ner_model = MagicMock()  # pyright: ignore[reportPrivateUsage]
    ner._ner_model.encode_labels.side_effect = fake_encode  # pyright: ignore[reportPrivateUsage]
    ner._ner_model.batch_predict_with_embeds.side_effect = fake_predict  # pyright: ignore[reportPrivateUsage]
    ner._labels = []  # pyright: ignore[reportPrivateUsage]
    ner._label_embeddings = []  # pyright: ignore[reportPrivateUsage]

    ner.refresh()
    assert lock.entries == 1
    assert ner._labels == ["Person"]  # pyright: ignore[reportPrivateUsage]

    res = ner._process_batch(["Alice visited Paris."])  # pyright: ignore[reportPrivateUsage]
    assert lock.entries == 2
    assert res == [[]]
