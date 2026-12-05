"""Story 062-reannotate-api: admins, modellers and data loaders start a reannotation through the API.

Interface under test (agreed design, human-approved):

- ``lang3s.services.domain.text.schemas.ReannotateRequest`` (pydantic, ``extra="forbid"``): ``document_ids``
  (``list[str] | None``, 1 to 10000 unique IDs) or ``all`` (``bool | None``, must be ``true`` when given), exactly one
  of the two; ``reason`` (required, one of ``model_upgrade``, ``new_model``, ``ontology_change``, ``other``); ``note``
  (``str | None``, at most 500 characters).
- ``lang3s.services.domain.text.router.documents_router`` (prefix ``/documents``), registered in
  ``lang3s.services.apps.main``. ``POST /documents/reannotate``, operation id ``documentsReannotate``, 202, ``Job``,
  documented 401/403/404/409/422 ``ErrorDetail`` responses. Dependencies: ``require_auth``,
  ``job.router.get_jobs_repository``, ``text.router.get_text_repository`` and ``deps.get_redis_client``.
- Handler order: ``Permissions.document.reannotate`` (403) -> ``JobRepository.get_active_count(JobType.Reannotation)``
  > 0 (409, counts ``waiting`` and ``running`` jobs) -> ``TextRepository.missing_document_ids(document_ids)`` non-empty
  (404, no job) -> ``JobRepository.create(JobCreateRequest(name=..., type_=JobType.Reannotation, metadata_json={...}),
  user.user_id)`` (an ``IntegrityError`` from the partial unique index answers 409) -> the job ``total`` is the number
  of selected documents (``len(document_ids)``, or ``TextRepository.count_documents(created_before=requested_at)`` for
  ``all``) -> a ``JOB_UPDATE`` event with the final job -> ``start_reannotation(job, document_ids, requested_at)``
  (``document_ids`` is ``None`` for ``all``; imported into the router module, like ``start_rebuild``) -> 202 with the
  job. ``metadata_json`` holds ``reason``, ``note``, ``selection`` (``"document_ids"`` or ``"all"``) and
  ``requested_at`` (ISO 8601, timezone-aware).
- New module ``lang3s.services.domain.text.reannotation``:

  - ``async def enqueue_reannotation(job, document_ids, *, requested_at, session_factory, redis_client=None,
    page_size=...) -> None``: pages through the selected documents ordered by id with
    ``TextRepository(session).reannotation_documents(after_id=..., limit=page_size, document_ids=...,
    created_before=...)`` (keyword arguments; returns ``(id, title, content)`` rows), and enqueues on
    ``config.annotation_queue_name`` one ``JobMessage(job_id=job.id, content=File(content=<text>, doc_id=<id>,
    metadata={"title": <title>}).model_dump())`` per document, then one ``JobMessage(job_id=job.id,
    status=JobStatus.Completed)``. ``all`` (``document_ids is None``) only covers documents with ``created_at <=
    requested_at``. On failure the job is marked Failed through ``JobRepository(session).update`` and a ``JOB_UPDATE``
    event is published (``publish_event``); the error is logged, not raised, and no Completed marker is enqueued.
  - ``start_reannotation(job, document_ids, requested_at) -> asyncio.Task``: schedules ``enqueue_reannotation`` in a
    background task (kept in a module-level set) with ``session_factory=async_db_session``.

- ``TextRepository.missing_document_ids(document_ids) -> list[str]``, ``TextRepository.count_documents(
  created_before=None) -> int``, ``TextRepository.reannotation_documents(*, after_id, limit, document_ids=None,
  created_before=None) -> list[tuple[str, str, str]]`` and ``JobRepository.get_active_count(job_type) -> int``.
- Alembic revision ``0005_single_active_reannotation`` (down ``0004_add_reannotation_job_type``) creates the partial
  unique index ``uq_jobs_single_active_reannotation`` on ``jobs (type)`` WHERE type is ``Reannotation`` and status is
  ``Waiting`` or ``Running`` (Postgres stores the enum member NAMES), also declared in ``JobModel.__table_args__``.

Postgres, Redis, the job repository and the queue are mocked. No models, GPU or network are used.
"""

import asyncio
import datetime
import importlib
import io
import json
import logging
import re
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import alembic.context
import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError, PendingRollbackError

from lang3s.core import config
from lang3s.core.schema import File, Job, JobCreateRequest, JobMessage, JobStatus, JobType, JobUpdateRequest
from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.db import get_db_session
from lang3s.services.common.deps import get_redis_client
from lang3s.services.common.errors import INTERNAL_ERROR, UnhandledExceptionMiddleware
from lang3s.services.common.event import EventType
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.job.models import JobModel
from lang3s.services.domain.job.repository import JobRepository
from lang3s.services.domain.job.router import get_jobs_repository
from lang3s.services.domain.text import router as text_router_module
from lang3s.services.domain.text.repository import TextRepository

URL = "/documents/reannotate"
SCHEMAS_MODULE = "lang3s.services.domain.text.schemas"
REANNOTATION_MODULE = "lang3s.services.domain.text.reannotation"

SERVICES_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = SERVICES_DIR / "alembic.ini"
NEW_REVISION = "0005_single_active_reannotation"
PREVIOUS_REVISION = "0004_add_reannotation_job_type"
INDEX_NAME = "uq_jobs_single_active_reannotation"

JOB_ID = 41
REASONS = ["model_upgrade", "new_model", "ontology_change", "other"]

# The JWT `permissions` claim better-auth issues for each role (frontend `permissions.ts`), with story 062's grant.
_PROJECT = ["create", "share", "update", "delete"]
_API_KEY = ["create", "update", "delete"]
_JOB = ["list", "get", "delete", "create"]
ROLE_CLAIMS: dict[str, dict[str, list[str]]] = {
    "admin": {
        "project": _PROJECT,
        "apiKey": _API_KEY,
        "job": _JOB,
        "metadata": ["edit"],
        "ontology": ["edit"],
        "analytics": ["rebuild"],
        "document": ["reannotate"],
    },
    "modeller": {
        "project": _PROJECT,
        "apiKey": _API_KEY,
        "job": _JOB,
        "metadata": ["edit"],
        "ontology": ["edit"],
        "document": ["reannotate"],
    },
    "dataLoader": {"project": _PROJECT, "apiKey": _API_KEY, "job": _JOB, "document": ["reannotate"]},
    "user": {},
    "analyst": {"project": _PROJECT},
}
ADMIN = AuthedUser(user_id="admin-1", role="admin", permissions=ROLE_CLAIMS["admin"])


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# ====================================================================================================================
# Module helpers: resolve the new names inside each test, so every test fails on its own until they exist.
# ====================================================================================================================
def _schemas() -> ModuleType:
    return importlib.import_module(SCHEMAS_MODULE)


def _reannotation() -> ModuleType:
    return importlib.import_module(REANNOTATION_MODULE)


def _documents_router() -> APIRouter:
    router = getattr(text_router_module, "documents_router", None)
    assert isinstance(router, APIRouter), "lang3s.services.domain.text.router.documents_router is missing"
    return router


def _get_text_repository() -> Any:
    return text_router_module.get_text_repository


def _call_arg(call: Any, index: int, name: str) -> Any:
    if len(call.args) > index:
        return call.args[index]
    return call.kwargs[name]


def _now() -> datetime.datetime:
    return datetime.datetime.now(tz=datetime.timezone.utc)


# ====================================================================================================================
# Route harness: fake job and text repositories, a fake Redis, and a recorded start_reannotation
# ====================================================================================================================
class FakeJobs:
    """Mocked ``JobRepository``: ``create`` and ``update`` behave like the real one on an in-memory job."""

    def __init__(self, active: int = 0) -> None:
        self.active = active
        self.job: Job | None = None
        self.create = AsyncMock(side_effect=self._create)
        self.update = AsyncMock(side_effect=self._update)
        self.get_active_count = AsyncMock(side_effect=self._active_count)
        self.get_running_count = AsyncMock(return_value=0)
        self.events: list[str] = []

    async def _active_count(self, job_type: JobType, *_a: Any, **_kw: Any) -> int:
        self.events.append("active-count")
        return self.active if job_type == JobType.Reannotation else 0

    async def _create(self, request: JobCreateRequest, user_id: str) -> Job:
        self.events.append("create")
        self.job = Job(
            id=JOB_ID,
            name=request.name,
            status=JobStatus.Waiting,
            type_=request.type_,
            user_id=user_id,
            total=int(getattr(request, "total", 0) or 0),
            completed=0,
            failed=0,
            created_at=_now(),
            metadata_json=dict(request.metadata_json),
        )
        return self.job

    async def _update(self, request: JobUpdateRequest) -> Job:
        assert self.job is not None and request.id == self.job.id
        data = self.job.model_dump()
        data["total"] += request.total
        data["completed"] += request.completed
        data["failed"] += request.failed
        if request.status is not None:
            data["status"] = request.status
        if request.metadata_json is not None:
            data["metadata_json"] = {**data["metadata_json"], **request.metadata_json}
        self.job = Job.model_validate(data)
        return self.job


# Phase 5: ``requested_at`` is the database clock (``TextRepository.database_now()``), not the API server's clock.
DB_NOW = datetime.datetime(2026, 6, 1, 8, 0, 0, tzinfo=datetime.timezone.utc)


class FakeTexts:
    """Mocked ``TextRepository`` over a set of stored document IDs."""

    def __init__(self, stored: set[str], count: int | None = None, events: list[str] | None = None) -> None:
        self.stored = stored
        self.count = len(stored) if count is None else count
        self.events = events if events is not None else []
        self.missing_document_ids = AsyncMock(side_effect=self._missing)
        self.count_documents = AsyncMock(side_effect=self._count)
        self.database_now = AsyncMock(side_effect=self._database_now)

    async def _missing(self, document_ids: list[str], *_a: Any, **_kw: Any) -> list[str]:
        self.events.append("missing")
        return [i for i in document_ids if i not in self.stored]

    async def _count(self, *_a: Any, **_kw: Any) -> int:
        self.events.append("count")
        return self.count

    async def _database_now(self) -> datetime.datetime:
        self.events.append("database-now")
        return DB_NOW


class RouteHarness:
    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        stored: set[str] | None = None,
        active: int = 0,
        count: int | None = None,
    ) -> None:
        self.jobs = FakeJobs(active)
        self.texts = FakeTexts(stored if stored is not None else {"d1", "d2", "d3"}, count, self.jobs.events)
        self.redis = MagicMock(name="redis")
        self.redis.publish_message = AsyncMock(return_value=1)
        self.redis.enqueue = AsyncMock(return_value=1)
        self.redis.enqueue_many = AsyncMock(return_value=1)
        self.start_reannotation = MagicMock(name="start_reannotation")
        monkeypatch.setattr(text_router_module, "start_reannotation", self.start_reannotation, raising=False)

    def client(self, user: AuthedUser | None = ADMIN) -> TestClient:
        app = FastAPI()

        @app.exception_handler(CodedException)
        async def _coded(request: Request, exc: CodedException):  # pyright: ignore[reportUnusedFunction]
            return await global_coded_exception_handler(request, exc)

        app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
        app.add_middleware(UnhandledExceptionMiddleware)
        app.include_router(_documents_router())
        if user is not None:
            app.dependency_overrides[require_auth] = lambda: user
        app.dependency_overrides[get_jobs_repository] = lambda: self.jobs
        app.dependency_overrides[_get_text_repository()] = lambda: self.texts
        app.dependency_overrides[get_redis_client] = lambda: self.redis
        app.dependency_overrides[get_db_session] = lambda: MagicMock(name="AsyncSession")
        return TestClient(app, raise_server_exceptions=False)

    def post(self, body: Any, user: AuthedUser | None = ADMIN) -> Any:
        return self.client(user).post(URL, json=body)

    def assert_nothing_started(self) -> None:
        self.jobs.create.assert_not_awaited()
        self.jobs.update.assert_not_awaited()
        self.start_reannotation.assert_not_called()
        self.redis.publish_message.assert_not_awaited()
        self.redis.enqueue.assert_not_awaited()
        self.redis.enqueue_many.assert_not_awaited()


@pytest.fixture
def route(monkeypatch: pytest.MonkeyPatch) -> RouteHarness:
    return RouteHarness(monkeypatch)


def _ids_body(ids: list[str], reason: str = "model_upgrade", **extra: Any) -> dict[str, Any]:
    return {"document_ids": ids, "reason": reason, **extra}


def _all_body(reason: str = "model_upgrade", **extra: Any) -> dict[str, Any]:
    return {"all": True, "reason": reason, **extra}


def _assert_error_detail(response: Any, code: int) -> dict[str, Any]:
    assert response.status_code == code, response.text
    body = response.json()
    assert body["code"] == code
    assert isinstance(body["detail"], str) and body["detail"]
    assert set(body) <= {"detail", "code", "reason"}, body
    assert "Traceback" not in body["detail"]
    return body


# ====================================================================================================================
# AC1: body validation
# ====================================================================================================================
TOO_MANY = [f"doc-{i:05d}" for i in range(10_001)]

INVALID_BODIES: list[tuple[str, Any]] = [
    ("empty-body", {}),
    ("neither-mode", {"reason": "model_upgrade"}),
    ("all-null-is-neither-mode", {"all": None, "reason": "model_upgrade"}),
    ("both-modes", {"document_ids": ["d1"], "all": True, "reason": "model_upgrade"}),
    ("all-false", {"all": False, "reason": "model_upgrade"}),
    ("all-false-with-ids", {"document_ids": ["d1"], "all": False, "reason": "model_upgrade"}),
    ("empty-id-list", {"document_ids": [], "reason": "model_upgrade"}),
    ("too-many-ids", {"document_ids": TOO_MANY, "reason": "model_upgrade"}),
    ("duplicate-ids", {"document_ids": ["d1", "d2", "d1"], "reason": "model_upgrade"}),
    ("missing-reason-ids", {"document_ids": ["d1"]}),
    ("missing-reason-all", {"all": True}),
    ("null-reason", {"all": True, "reason": None}),
    ("unknown-reason", {"all": True, "reason": "because"}),
    ("reason-wrong-case", {"all": True, "reason": "MODEL_UPGRADE"}),
    ("note-too-long", {"all": True, "reason": "other", "note": "n" * 501}),
    ("unknown-field", {"all": True, "reason": "other", "force": True}),
    ("ids-not-a-list", {"document_ids": "d1", "reason": "other"}),
    ("ids-not-strings", {"document_ids": [1, 2], "reason": "other"}),
    ("all-not-a-bool", {"all": "maybe", "reason": "other"}),
    ("note-not-a-string", {"all": True, "reason": "other", "note": 5}),
    ("body-is-a-list", [{"all": True, "reason": "other"}]),
]


@pytest.mark.parametrize("body", [b for _, b in INVALID_BODIES], ids=[n for n, _ in INVALID_BODIES])
def test_ac1_invalid_body_returns_422_error_detail_and_starts_nothing(route: RouteHarness, body: Any):
    response = route.post(body)

    payload = _assert_error_detail(response, 422)
    assert payload["reason"] == "validation_error"
    route.assert_nothing_started()
    route.texts.missing_document_ids.assert_not_awaited()


def test_ac1_422_detail_does_not_echo_the_rejected_note(route: RouteHarness):
    note = "secret-" + "x" * 500
    response = route.post(_all_body(note=note))

    payload = _assert_error_detail(response, 422)
    assert note not in payload["detail"]


@pytest.mark.parametrize("ids", [["d1"], ["d3", "d1", "d2"]], ids=["one-id", "several-ids"])
def test_ac1_document_ids_selection_is_accepted(route: RouteHarness, ids: list[str]):
    response = route.post(_ids_body(ids))

    assert response.status_code == 202, response.text


def test_ac1_exactly_10000_unique_ids_are_accepted(monkeypatch: pytest.MonkeyPatch):
    ids = [f"doc-{i:05d}" for i in range(10_000)]
    harness = RouteHarness(monkeypatch, stored=set(ids))

    response = harness.post(_ids_body(ids))

    assert response.status_code == 202, response.text
    assert response.json()["total"] == 10_000


def test_ac1_all_true_selection_is_accepted(route: RouteHarness):
    response = route.post(_all_body())

    assert response.status_code == 202, response.text


@pytest.mark.parametrize("reason", REASONS)
def test_ac1_every_reason_is_accepted(route: RouteHarness, reason: str):
    response = route.post(_all_body(reason=reason))

    assert response.status_code == 202, response.text


@pytest.mark.parametrize("note", ["", "short note", "n" * 500, None], ids=["empty", "short", "500-chars", "null"])
def test_ac1_optional_note_up_to_500_chars_is_accepted(route: RouteHarness, note: str | None):
    response = route.post(_all_body(note=note))

    assert response.status_code == 202, response.text


def test_ac1_reannotate_request_model_accepts_each_mode():
    ReannotateRequest = _schemas().ReannotateRequest

    by_ids = ReannotateRequest.model_validate({"document_ids": ["a", "b"], "reason": "new_model"})
    assert by_ids.document_ids == ["a", "b"]
    assert not by_ids.all
    assert by_ids.note is None

    everything = ReannotateRequest.model_validate({"all": True, "reason": "ontology_change", "note": "v2 ontology"})
    assert everything.all is True
    assert everything.document_ids is None
    assert everything.note == "v2 ontology"
    assert everything.reason == "ontology_change"


@pytest.mark.parametrize("body", [b for _, b in INVALID_BODIES if isinstance(b, dict)])
def test_ac1_reannotate_request_model_rejects_invalid_bodies(body: dict[str, Any]):
    from pydantic import ValidationError

    ReannotateRequest = _schemas().ReannotateRequest

    with pytest.raises(ValidationError):
        ReannotateRequest.model_validate(body)


def test_ac1_reannotate_request_forbids_extra_fields():
    ReannotateRequest = _schemas().ReannotateRequest

    assert ReannotateRequest.model_config.get("extra") == "forbid"


# ====================================================================================================================
# AC2: the reannotation job, owned by the caller, with reason and note; 202 with the Job and a JOB_UPDATE event
# ====================================================================================================================
def test_ac2_returns_202_with_the_new_reannotation_job(route: RouteHarness):
    response = route.post(_ids_body(["d1", "d2"]))

    assert response.status_code == 202, response.text
    body = response.json()
    assert route.jobs.job is not None
    assert body == route.jobs.job.model_dump(mode="json")
    assert body["id"] == JOB_ID
    assert body["type_"] == "reannotation"
    assert body["user_id"] == "admin-1"


def test_ac2_creates_one_reannotation_job_owned_by_the_caller(route: RouteHarness):
    route.post(_ids_body(["d1"]))

    route.jobs.create.assert_awaited_once()
    request, user_id = route.jobs.create.await_args.args  # pyright: ignore[reportOptionalMemberAccess]
    assert isinstance(request, JobCreateRequest)
    assert request.type_ == JobType.Reannotation
    assert request.name
    assert user_id == "admin-1"


@pytest.mark.parametrize("role", ["modeller", "dataLoader"])
def test_ac2_job_is_owned_by_the_calling_user_of_any_allowed_role(route: RouteHarness, role: str):
    user = AuthedUser(user_id=f"{role}-7", role=role, permissions=ROLE_CLAIMS[role])

    response = route.post(_all_body(), user=user)

    assert response.status_code == 202, response.text
    assert route.jobs.create.await_args.args[1] == f"{role}-7"  # pyright: ignore[reportOptionalMemberAccess]
    assert response.json()["user_id"] == f"{role}-7"


@pytest.mark.parametrize("reason", REASONS)
def test_ac2_reason_and_note_are_stored_on_the_job(route: RouteHarness, reason: str):
    response = route.post(_ids_body(["d1"], reason=reason, note="upgraded to v3"))

    request = route.jobs.create.await_args.args[0]  # pyright: ignore[reportOptionalMemberAccess]
    assert request.metadata_json["reason"] == reason
    assert request.metadata_json["note"] == "upgraded to v3"
    assert response.json()["metadata_json"]["reason"] == reason
    assert response.json()["metadata_json"]["note"] == "upgraded to v3"


def test_ac2_note_is_none_when_not_given(route: RouteHarness):
    route.post(_all_body(reason="other"))

    request = route.jobs.create.await_args.args[0]  # pyright: ignore[reportOptionalMemberAccess]
    assert request.metadata_json["reason"] == "other"
    assert request.metadata_json.get("note") is None


@pytest.mark.parametrize(
    ("body", "selection"),
    [(_ids_body(["d1"]), "document_ids"), (_all_body(), "all")],
    ids=["document_ids", "all"],
)
def test_ac2_job_metadata_records_the_selection_mode_and_request_time(
    route: RouteHarness, body: dict[str, Any], selection: str
):
    route.post(body)

    metadata = route.jobs.create.await_args.args[0].metadata_json  # pyright: ignore[reportOptionalMemberAccess]
    assert metadata["selection"] == selection
    json.dumps(metadata)  # stored as JSONB
    requested_at = datetime.datetime.fromisoformat(metadata["requested_at"])
    assert requested_at.tzinfo is not None
    # Phase 5: the request time is read from Postgres, the same clock that sets documents.created_at.
    assert requested_at == DB_NOW
    route.texts.database_now.assert_awaited_once()


def test_ac2_job_total_is_the_number_of_requested_documents(route: RouteHarness):
    response = route.post(_ids_body(["d3", "d1"]))

    assert response.json()["total"] == 2


def test_ac2_all_job_total_counts_documents_stored_when_the_request_was_made(monkeypatch: pytest.MonkeyPatch):
    harness = RouteHarness(monkeypatch, stored={"d1"}, count=1234)

    response = harness.post(_all_body())

    assert response.status_code == 202, response.text
    assert response.json()["total"] == 1234
    harness.texts.count_documents.assert_awaited_once()
    call = harness.texts.count_documents.await_args
    created_before = _call_arg(call, 0, "created_before")
    metadata = harness.jobs.create.await_args.args[0].metadata_json  # pyright: ignore[reportOptionalMemberAccess]
    assert created_before == datetime.datetime.fromisoformat(metadata["requested_at"])
    assert created_before == DB_NOW


def test_ac2_all_selection_does_not_look_up_missing_ids(route: RouteHarness):
    route.post(_all_body())

    route.texts.missing_document_ids.assert_not_awaited()


def test_ac2_publishes_a_job_update_event_with_the_returned_job(route: RouteHarness):
    response = route.post(_ids_body(["d1", "d2"]))

    route.redis.publish_message.assert_awaited()
    channel, message = route.redis.publish_message.await_args.args  # pyright: ignore[reportOptionalMemberAccess]
    assert channel == config.events_channel
    assert message == {"type": EventType.JOB_UPDATE.value, "userId": "admin-1", "payload": response.json()}


@pytest.mark.parametrize(
    ("body", "expected_ids"),
    [(_ids_body(["d3", "d1"]), ["d1", "d3"]), (_all_body(), None)],
    ids=["document_ids", "all"],
)
def test_ac2_starts_the_background_enqueue_once_with_the_job_and_selection(
    route: RouteHarness, body: dict[str, Any], expected_ids: list[str] | None
):
    response = route.post(body)

    assert response.status_code == 202, response.text
    route.start_reannotation.assert_called_once()
    call = route.start_reannotation.call_args
    job = _call_arg(call, 0, "job")
    document_ids = _call_arg(call, 1, "document_ids")
    requested_at = _call_arg(call, 2, "requested_at")
    assert isinstance(job, Job)
    assert job.model_dump(mode="json") == response.json()
    if expected_ids is None:
        assert document_ids is None
    else:
        assert sorted(document_ids) == expected_ids
    metadata = response.json()["metadata_json"]
    assert requested_at == datetime.datetime.fromisoformat(metadata["requested_at"])
    assert requested_at == DB_NOW
    # Nothing is enqueued inline by the request: the background task owns the queue writes.
    route.redis.enqueue.assert_not_awaited()
    route.redis.enqueue_many.assert_not_awaited()


def test_ac2_route_is_in_the_app_openapi():
    spec = main_app.openapi()
    assert URL in spec["paths"], "POST /documents/reannotate is not registered in the main app"
    operation = spec["paths"][URL]["post"]
    assert operation["operationId"] == "documentsReannotate"
    responses = operation["responses"]
    assert "202" in responses
    assert responses["202"]["content"]["application/json"]["schema"]["$ref"].endswith("/Job")
    for code in ("401", "403", "404", "409", "422"):
        assert code in responses, f"missing {code} response"
        assert responses[code]["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorDetail")
    body_schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert body_schema["$ref"].endswith("/ReannotateRequest")


# ====================================================================================================================
# AC4: a missing document ID returns 404 and creates no job
# ====================================================================================================================
@pytest.mark.parametrize(
    "ids", [["d1", "nope"], ["nope"], ["ghost-1", "ghost-2"]], ids=["one-missing", "only-missing", "all-missing"]
)
def test_ac4_missing_document_id_returns_404_error_detail_and_creates_no_job(route: RouteHarness, ids: list[str]):
    response = route.post(_ids_body(ids))

    _assert_error_detail(response, 404)
    route.assert_nothing_started()


def test_ac4_existence_is_checked_for_every_requested_id(route: RouteHarness):
    route.post(_ids_body(["d2", "d1", "d3"]))

    route.texts.missing_document_ids.assert_awaited_once()
    checked = _call_arg(route.texts.missing_document_ids.await_args, 0, "document_ids")
    assert sorted(checked) == ["d1", "d2", "d3"]


def test_ac4_ids_are_checked_before_the_job_is_created(route: RouteHarness):
    route.post(_ids_body(["d1"]))

    assert route.jobs.events.index("missing") < route.jobs.events.index("create")


# ====================================================================================================================
# AC5: 409 while another reannotation job is waiting or running
# ====================================================================================================================
def test_ac5_active_reannotation_job_returns_409_error_detail(monkeypatch: pytest.MonkeyPatch):
    harness = RouteHarness(monkeypatch, active=1)

    response = harness.post(_all_body())

    _assert_error_detail(response, 409)
    harness.assert_nothing_started()
    harness.jobs.get_active_count.assert_awaited()
    assert _call_arg(harness.jobs.get_active_count.await_args, 0, "job_type") == JobType.Reannotation


def test_ac5_conflict_is_checked_before_missing_ids(monkeypatch: pytest.MonkeyPatch):
    harness = RouteHarness(monkeypatch, active=1)

    response = harness.post(_ids_body(["d1", "nope"]))

    _assert_error_detail(response, 409)
    harness.assert_nothing_started()


def test_ac5_no_active_job_is_checked_before_creating(route: RouteHarness):
    route.post(_ids_body(["d1"]))

    assert route.jobs.events.index("active-count") < route.jobs.events.index("create")


def test_ac5_unique_index_race_on_create_returns_409(route: RouteHarness):
    route.jobs.create.side_effect = IntegrityError(
        "INSERT INTO jobs", {}, Exception("uq_jobs_single_active_reannotation")
    )

    response = route.post(_ids_body(["d1"]))

    body = _assert_error_detail(response, 409)
    assert "uq_jobs" not in body["detail"]
    assert "INSERT" not in body["detail"]
    route.start_reannotation.assert_not_called()
    route.redis.publish_message.assert_not_awaited()


# ====================================================================================================================
# AC6: document:reannotate, granted to admin, modeller and dataLoader; others get 403, no JWT gets 401
# ====================================================================================================================
@pytest.mark.parametrize("role", ["admin", "modeller", "dataLoader"])
def test_ac6_roles_with_document_reannotate_may_reannotate(route: RouteHarness, role: str):
    user = AuthedUser(user_id=f"u-{role}", role=role, permissions=ROLE_CLAIMS[role])

    response = route.post(_ids_body(["d1"]), user=user)

    assert response.status_code == 202, response.text


@pytest.mark.parametrize(
    "user",
    [
        AuthedUser(user_id="u1", role="user", permissions=ROLE_CLAIMS["user"]),
        AuthedUser(user_id="u2", role="analyst", permissions=ROLE_CLAIMS["analyst"]),
        # The role name alone grants nothing: the JWT claim is what is checked.
        AuthedUser(
            user_id="u3", role="admin", permissions={k: v for k, v in ROLE_CLAIMS["admin"].items() if k != "document"}
        ),
        AuthedUser(user_id="u4", role="dataLoader", permissions={"document": ["read"]}),
        AuthedUser(user_id="u5", role="modeller", permissions={"analytics": ["rebuild"], "job": ["create"]}),
    ],
    ids=["user", "analyst", "admin-without-claim", "other-document-claim", "other-claims"],
)
def test_ac6_users_without_document_reannotate_get_403(monkeypatch: pytest.MonkeyPatch, user: AuthedUser):
    # An active job and a missing ID too: the permission check comes first.
    harness = RouteHarness(monkeypatch, active=1)

    response = harness.post(_ids_body(["d1", "nope"]), user=user)

    _assert_error_detail(response, 403)
    harness.assert_nothing_started()
    harness.jobs.get_active_count.assert_not_awaited()
    harness.texts.missing_document_ids.assert_not_awaited()


def test_ac6_request_without_jwt_gets_401(route: RouteHarness):
    response = route.post(_all_body(), user=None)

    _assert_error_detail(response, 401)
    route.assert_nothing_started()


def test_ac6_request_with_invalid_jwt_gets_401(route: RouteHarness):
    response = route.client(user=None).post(URL, json=_all_body(), headers={"Authorization": "Bearer not-a-jwt"})

    assert response.status_code == 401
    route.assert_nothing_started()


# ====================================================================================================================
# AC3: the background enqueue builds batches from the stored title and text; `all` covers documents stored at request
# ====================================================================================================================
REQUESTED_AT = datetime.datetime(2026, 12, 2, 12, 0, 0, tzinfo=datetime.timezone.utc)


@dataclass
class StoredDoc:
    id: str
    title: str
    content: str
    created_at: datetime.datetime


def _stored(doc_id: str, *, minutes: int = -60) -> StoredDoc:
    return StoredDoc(
        id=doc_id,
        title=f"Stored title {doc_id}",
        content=f"Stored text of {doc_id}. It has two sentences.",
        created_at=REQUESTED_AT + datetime.timedelta(minutes=minutes),
    )


class FakeTextStore:
    """Stands in for ``TextRepository(session)`` in the reannotation module: pages of ``(id, title, content)``."""

    def __init__(self, docs: list[StoredDoc], *, fail_on_call: int | None = None) -> None:
        self.docs = sorted(docs, key=lambda d: d.id)
        self.fail_on_call = fail_on_call
        self.calls: list[dict[str, Any]] = []
        self.sessions: list[Any] = []

    def factory(self, session: Any) -> "FakeTextStore":
        self.sessions.append(session)
        return self

    async def reannotation_documents(
        self,
        *,
        after_id: str | None = None,
        limit: int,
        document_ids: list[str] | None = None,
        created_before: datetime.datetime | None = None,
    ) -> list[tuple[str, str, str]]:
        self.calls.append(
            {"after_id": after_id, "limit": limit, "document_ids": document_ids, "created_before": created_before}
        )
        if self.fail_on_call is not None and len(self.calls) >= self.fail_on_call:
            raise ConnectionError("postgres went away")
        wanted = None if document_ids is None else set(document_ids)
        rows = [
            d
            for d in self.docs
            if (after_id is None or d.id > after_id)
            and (wanted is None or d.id in wanted)
            and (created_before is None or d.created_at <= created_before)
        ]
        return [(d.id, d.title, d.content) for d in rows[:limit]]


class FakeQueue:
    """Fake Redis client recording queue writes; ``fail_on_write`` (1-based) makes that write raise."""

    def __init__(self, fail_on_write: int | None = None) -> None:
        self.fail_on_write = fail_on_write
        self.writes = 0
        self.queued: list[tuple[str, dict[str, Any]]] = []
        self.published: list[tuple[str, Any]] = []

    @staticmethod
    def _normalize(item: Any) -> dict[str, Any]:
        if isinstance(item, JobMessage):
            return item.model_dump(mode="json")
        if isinstance(item, (str, bytes)):
            item = json.loads(item)
        return JobMessage.model_validate(item).model_dump(mode="json")

    def _write(self, queue: str, items: list[Any]) -> int:
        self.writes += 1
        if self.fail_on_write is not None and self.writes >= self.fail_on_write:
            raise ConnectionError("redis went away")
        self.queued.extend((queue, self._normalize(i)) for i in items)
        return len(self.queued)

    async def enqueue(self, queue_name: str, item: Any) -> int:
        return self._write(queue_name, [item])

    async def enqueue_many(self, queue_name: str, items: Any) -> int:
        return self._write(queue_name, list(items))

    async def publish_message(self, channel: str, message: Any) -> int:
        self.published.append((channel, message))
        return 1

    def messages(self) -> list[dict[str, Any]]:
        return [m for _, m in self.queued]


class Sessions:
    """Fake ``session_factory``: every call opens a new, distinguishable session."""

    def __init__(self) -> None:
        self.opened: list[SimpleNamespace] = []
        self.open: set[str] = set()

    def __call__(self) -> AbstractAsyncContextManager[SimpleNamespace]:
        return self._session()

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[SimpleNamespace]:
        session = SimpleNamespace(name=f"session-{len(self.opened) + 1}")
        self.opened.append(session)
        self.open.add(session.name)
        try:
            yield session
        finally:
            self.open.discard(session.name)


class JobUpdates:
    """Mocked ``JobRepository(session)`` and ``publish_event`` for the background task."""

    def __init__(self, job: Job) -> None:
        self.job = job
        self.updates: list[JobUpdateRequest] = []
        self.publish_event = AsyncMock(return_value=1)

    def factory(self, _session: Any) -> MagicMock:
        repository = MagicMock(name="JobRepository()")

        async def update(request: JobUpdateRequest) -> Job:
            self.updates.append(request)
            data = self.job.model_dump()
            if request.status is not None:
                data["status"] = request.status
            data["total"] += request.total
            data["completed"] += request.completed
            data["failed"] += request.failed
            self.job = Job.model_validate(data)
            return self.job

        repository.update = AsyncMock(side_effect=update)
        return repository


def _job(**overrides: Any) -> Job:
    values: dict[str, Any] = {
        "id": JOB_ID,
        "name": "Reannotation",
        "status": JobStatus.Waiting,
        "type_": JobType.Reannotation,
        "user_id": "admin-1",
        "total": 0,
        "completed": 0,
        "failed": 0,
        "created_at": REQUESTED_AT,
        "metadata_json": {"reason": "model_upgrade", "note": None},
    }
    values.update(overrides)
    return Job.model_validate(values)


def _install(monkeypatch: pytest.MonkeyPatch, store: FakeTextStore, job: Job) -> tuple[ModuleType, JobUpdates]:
    module = _reannotation()
    updates = JobUpdates(job)
    monkeypatch.setattr(module, "TextRepository", store.factory)
    monkeypatch.setattr(module, "JobRepository", updates.factory)
    monkeypatch.setattr(module, "publish_event", updates.publish_event)
    return module, updates


async def _enqueue(
    module: ModuleType,
    job: Job,
    document_ids: list[str] | None,
    queue: FakeQueue,
    *,
    page_size: int = 2,
    requested_at: datetime.datetime = REQUESTED_AT,
) -> Sessions:
    sessions = Sessions()
    await module.enqueue_reannotation(
        job,
        document_ids,
        requested_at=requested_at,
        session_factory=sessions,
        redis_client=queue,
        page_size=page_size,
    )
    return sessions


def _file_message(doc: StoredDoc) -> dict[str, Any]:
    return JobMessage(
        job_id=JOB_ID,
        content=File(content=doc.content, doc_id=doc.id, metadata={"title": doc.title}).model_dump(),
    ).model_dump(mode="json")


def _completed_message() -> dict[str, Any]:
    return JobMessage(job_id=JOB_ID, status=JobStatus.Completed).model_dump(mode="json")


DOCS = [_stored(f"d{i}") for i in range(1, 6)]


@pytest.mark.anyio
async def test_ac3_selected_documents_are_enqueued_from_their_stored_title_and_text(monkeypatch: pytest.MonkeyPatch):
    store = FakeTextStore(DOCS)
    module, _ = _install(monkeypatch, store, _job())
    queue = FakeQueue()

    await _enqueue(module, _job(), ["d4", "d2", "d5"], queue, page_size=2)

    by_id = {d.id: d for d in DOCS}
    assert queue.messages() == [
        _file_message(by_id["d2"]),
        _file_message(by_id["d4"]),
        _file_message(by_id["d5"]),
        _completed_message(),
    ]
    assert {q for q, _ in queue.queued} == {config.annotation_queue_name}


@pytest.mark.anyio
async def test_ac3_every_file_message_carries_the_job_id_doc_id_and_title(monkeypatch: pytest.MonkeyPatch):
    store = FakeTextStore(DOCS)
    module, _ = _install(monkeypatch, store, _job())
    queue = FakeQueue()

    await _enqueue(module, _job(), ["d1", "d3"], queue)

    files = [m for m in queue.messages() if m["status"] != JobStatus.Completed.value]
    assert len(files) == 2
    for message in files:
        assert message["job_id"] == JOB_ID
        file = File.model_validate(message["content"])
        stored = next(d for d in DOCS if d.id == file.doc_id)
        assert file.content == stored.content
        assert file.metadata == {"title": stored.title}


@pytest.mark.anyio
@pytest.mark.parametrize("page_size", [1, 2, 3, 5, 500])
async def test_ac3_all_selection_enqueues_every_stored_document_in_id_order(
    monkeypatch: pytest.MonkeyPatch, page_size: int
):
    store = FakeTextStore(list(reversed(DOCS)))
    module, _ = _install(monkeypatch, store, _job())
    queue = FakeQueue()

    await _enqueue(module, _job(), None, queue, page_size=page_size)

    assert queue.messages() == [*(_file_message(d) for d in DOCS), _completed_message()]
    assert all(call["limit"] == page_size for call in store.calls)


@pytest.mark.anyio
async def test_ac3_all_selection_excludes_documents_added_after_the_request(monkeypatch: pytest.MonkeyPatch):
    early = [_stored("a1", minutes=-600), _stored("c3", minutes=-1), _stored("e5", minutes=0)]
    late = [_stored("b2", minutes=1), _stored("d4", minutes=30)]
    store = FakeTextStore([*early, *late])
    module, _ = _install(monkeypatch, store, _job())
    queue = FakeQueue()

    await _enqueue(module, _job(), None, queue, page_size=2)

    assert queue.messages() == [*(_file_message(d) for d in early), _completed_message()]
    assert store.calls and all(call["created_before"] == REQUESTED_AT for call in store.calls)


@pytest.mark.anyio
async def test_ac3_pages_are_read_by_keyset_on_document_id(monkeypatch: pytest.MonkeyPatch):
    store = FakeTextStore(DOCS)
    module, _ = _install(monkeypatch, store, _job())
    queue = FakeQueue()

    await _enqueue(module, _job(), None, queue, page_size=2)

    assert [c["after_id"] for c in store.calls[:3]] == [None, "d2", "d4"]


@pytest.mark.anyio
async def test_ac3_document_ids_selection_only_reads_the_requested_documents(monkeypatch: pytest.MonkeyPatch):
    store = FakeTextStore(DOCS)
    module, _ = _install(monkeypatch, store, _job())
    queue = FakeQueue()

    await _enqueue(module, _job(), ["d5", "d1"], queue, page_size=10)

    assert store.calls
    # Phase 5: the ids are sorted and each read gets only its page's slice (here one page holds both).
    assert [c["document_ids"] for c in store.calls if c["document_ids"]] == [["d1", "d5"]]
    assert [File.model_validate(m["content"]).doc_id for m in queue.messages()[:-1]] == ["d1", "d5"]


@pytest.mark.anyio
async def test_ac3_completed_marker_is_enqueued_once_and_last(monkeypatch: pytest.MonkeyPatch):
    store = FakeTextStore(DOCS)
    module, _ = _install(monkeypatch, store, _job())
    queue = FakeQueue()

    await _enqueue(module, _job(), None, queue, page_size=2)

    statuses = [m["status"] for m in queue.messages()]
    assert statuses.count(JobStatus.Completed.value) == 1
    assert statuses[-1] == JobStatus.Completed.value


@pytest.mark.anyio
async def test_ac3_empty_corpus_enqueues_only_the_completed_marker(monkeypatch: pytest.MonkeyPatch):
    store = FakeTextStore([])
    module, _ = _install(monkeypatch, store, _job())
    queue = FakeQueue()

    await _enqueue(module, _job(), None, queue)

    assert queue.messages() == [_completed_message()]


@pytest.mark.anyio
async def test_ac3_sessions_are_closed_when_the_enqueue_finishes(monkeypatch: pytest.MonkeyPatch):
    store = FakeTextStore(DOCS)
    module, _ = _install(monkeypatch, store, _job())

    sessions = await _enqueue(module, _job(), None, FakeQueue())

    assert sessions.opened, "the enqueue must read documents through session_factory"
    assert sessions.open == set()
    assert set(map(id, store.sessions)) <= set(map(id, sessions.opened))


@pytest.mark.anyio
@pytest.mark.parametrize("failure", ["queue", "database"])
async def test_ac3_failed_enqueue_marks_the_job_failed_and_logs_without_raising(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, failure: str
):
    store = FakeTextStore(DOCS, fail_on_call=2 if failure == "database" else None)
    module, updates = _install(monkeypatch, store, _job())
    queue = FakeQueue(fail_on_write=1 if failure == "queue" else None)

    with caplog.at_level(logging.ERROR):
        await _enqueue(module, _job(), None, queue, page_size=1)

    assert [u.status for u in updates.updates if u.status is not None][-1] == JobStatus.Failed
    assert all(u.id == JOB_ID for u in updates.updates)
    updates.publish_event.assert_awaited()
    kwargs = updates.publish_event.await_args.kwargs  # pyright: ignore[reportOptionalMemberAccess]
    assert kwargs["event_type"] == EventType.JOB_UPDATE
    assert kwargs["payload"]["status"] == JobStatus.Failed.value
    assert kwargs["user_id"] == "admin-1"
    assert JobStatus.Completed.value not in [m["status"] for m in queue.messages()]
    assert [r for r in caplog.records if r.levelno >= logging.ERROR and r.name.startswith("lang3s.services")]


@pytest.mark.anyio
async def test_ac3_start_reannotation_runs_the_enqueue_in_the_background(monkeypatch: pytest.MonkeyPatch):
    module = _reannotation()
    started = asyncio.Event()
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    async def fake_enqueue(*args: Any, **kwargs: Any) -> None:
        calls.append((args, kwargs))
        started.set()

    monkeypatch.setattr(module, "enqueue_reannotation", fake_enqueue)
    job = _job()

    task = module.start_reannotation(job, ["d1", "d2"], REQUESTED_AT)
    assert calls == []  # scheduled, not awaited inline
    await asyncio.wait_for(started.wait(), timeout=5)
    assert isinstance(task, asyncio.Task)
    await task

    (args, kwargs), *_ = calls
    assert len(calls) == 1
    assert (args[0] if args else kwargs["job"]) == job
    assert (args[1] if len(args) > 1 else kwargs["document_ids"]) == ["d1", "d2"]
    assert kwargs["requested_at"] == REQUESTED_AT
    assert callable(kwargs["session_factory"])


@pytest.mark.anyio
async def test_ac3_start_reannotation_passes_none_for_all(monkeypatch: pytest.MonkeyPatch):
    module = _reannotation()
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    async def fake_enqueue(*args: Any, **kwargs: Any) -> None:
        calls.append((args, kwargs))

    monkeypatch.setattr(module, "enqueue_reannotation", fake_enqueue)

    await module.start_reannotation(_job(), None, REQUESTED_AT)

    (args, kwargs), *_ = calls
    assert (args[1] if len(args) > 1 else kwargs["document_ids"]) is None


# ====================================================================================================================
# AC3 / AC4 / AC5: the repository queries, against a fake AsyncSession that records the compiled SQL
# ====================================================================================================================
def _sql(stmt: Any) -> str:
    try:
        compiled = stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    except Exception:
        compiled = stmt.compile(dialect=postgresql.dialect())
    return " ".join(str(compiled).split())


class _Result:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[Any, ...]]:
        return list(self._rows)

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.all()

    def tuples(self) -> "_Result":
        return self

    def __iter__(self):
        return iter(self.all())

    def scalars(self) -> "_Scalars":
        return _Scalars([r[0] for r in self._rows])

    def scalar(self) -> Any:
        return self._rows[0][0] if self._rows else None

    def scalar_one(self) -> Any:
        return self.scalar()


class _Scalars:
    def __init__(self, values: list[Any]) -> None:
        self._values = values

    def all(self) -> list[Any]:
        return list(self._values)

    def __iter__(self):
        return iter(self._values)

    def first(self) -> Any:
        return self._values[0] if self._values else None


class RecordingSession:
    """Fake ``AsyncSession`` returning canned rows for every statement and recording the SQL."""

    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows
        self.statements: list[str] = []

    async def execute(self, stmt: Any, *_a: Any, **_kw: Any) -> _Result:
        self.statements.append(_sql(stmt))
        return _Result(self.rows)

    async def scalars(self, stmt: Any, *_a: Any, **_kw: Any) -> _Scalars:
        self.statements.append(_sql(stmt))
        return _Scalars([r[0] for r in self.rows])

    async def scalar(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        self.statements.append(_sql(stmt))
        return self.rows[0][0] if self.rows else None


@pytest.mark.anyio
async def test_ac4_missing_document_ids_returns_the_ids_not_stored():
    session = RecordingSession([("d1",), ("d3",)])

    missing = await TextRepository(session).missing_document_ids(["d1", "d2", "d3", "d4"])  # type: ignore[arg-type]

    assert sorted(missing) == ["d2", "d4"]
    assert session.statements
    sql = session.statements[0]
    assert "FROM documents" in sql
    assert re.search(r"documents\.id IN \(", sql), sql


@pytest.mark.anyio
async def test_ac4_missing_document_ids_is_empty_when_all_are_stored():
    session = RecordingSession([("d1",), ("d2",)])

    missing = await TextRepository(session).missing_document_ids(["d2", "d1"])  # type: ignore[arg-type]

    assert list(missing) == []


@pytest.mark.anyio
async def test_ac3_count_documents_counts_documents_created_up_to_the_request():
    session = RecordingSession([(7,)])

    count = await TextRepository(session).count_documents(created_before=REQUESTED_AT)  # type: ignore[arg-type]

    assert count == 7
    (sql,) = session.statements
    assert "count(" in sql.lower()
    assert "FROM documents" in sql
    assert re.search(r"documents\.created_at <= ", sql), sql


@pytest.mark.anyio
async def test_ac3_reannotation_documents_reads_title_and_text_by_keyset():
    rows = [("d3", "Title 3", "Text 3"), ("d4", "Title 4", "Text 4")]
    session = RecordingSession(rows)

    result = await TextRepository(session).reannotation_documents(  # type: ignore[arg-type]
        after_id="d2", limit=2, document_ids=None, created_before=REQUESTED_AT
    )

    assert [tuple(r) for r in result] == rows
    (sql,) = session.statements
    assert "documents.title" in sql
    assert "texts.content" in sql
    assert re.search(r"\bJOIN (?:texts|documents)\b", sql), sql
    assert re.search(r"documents\.id > 'd2'", sql), sql
    assert re.search(r"documents\.created_at <= ", sql), sql
    assert re.search(r"ORDER BY documents\.id( ASC)? LIMIT 2\b", sql), sql
    assert "OFFSET" not in sql


@pytest.mark.anyio
async def test_ac3_reannotation_documents_filters_to_the_requested_ids():
    session = RecordingSession([("d1", "Title 1", "Text 1")])

    await TextRepository(session).reannotation_documents(  # type: ignore[arg-type]
        after_id=None, limit=500, document_ids=["d1", "d5"], created_before=None
    )

    (sql,) = session.statements
    assert re.search(r"documents\.id IN \('d1', 'd5'\)", sql), sql
    assert "documents.id >" not in sql
    assert "created_at" not in sql.split("WHERE", 1)[-1]
    assert re.search(r"ORDER BY documents\.id( ASC)? LIMIT 500\b", sql), sql


@pytest.mark.anyio
async def test_ac5_get_active_count_counts_waiting_and_running_jobs_of_the_type():
    session = RecordingSession([(2,)])

    count = await JobRepository(session).get_active_count(JobType.Reannotation)  # type: ignore[arg-type]

    assert count == 2
    (sql,) = session.statements
    assert "count(" in sql.lower()
    assert "FROM jobs" in sql
    assert "jobs.type = 'Reannotation'" in sql
    assert "'Waiting'" in sql and "'Running'" in sql
    assert "'Completed'" not in sql and "'Failed'" not in sql


# ====================================================================================================================
# AC5: migration 0005 adds a partial unique index allowing one waiting or running reannotation job
# ====================================================================================================================
def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))


def test_ac5_single_active_reannotation_revision_is_the_single_head_after_0004():
    script = _script()
    # Story 082 adds 0006_add_topics_table on top, so 0005 is in the single linear history rather than the head.
    heads = script.get_heads()
    assert len(heads) == 1, heads
    assert NEW_REVISION in {r.revision for r in script.walk_revisions()}
    rev = script.get_revision(NEW_REVISION)
    assert rev is not None
    assert rev.down_revision == PREVIOUS_REVISION


def _offline_sql(monkeypatch: pytest.MonkeyPatch, direction: str) -> str:
    script = _script()
    assert NEW_REVISION in {r.revision for r in script.walk_revisions()}, f"revision {NEW_REVISION} missing"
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
    return " ".join(buf.getvalue().split())


def test_ac5_upgrade_creates_the_partial_unique_index(monkeypatch: pytest.MonkeyPatch):
    sql = _offline_sql(monkeypatch, "upgrade")

    match = re.search(
        rf"CREATE UNIQUE INDEX (?:IF NOT EXISTS )?\"?{INDEX_NAME}\"? ON \"?jobs\"? \(\"?type\"?\) WHERE (?P<where>.+)",
        sql,
        re.IGNORECASE,
    )
    assert match, sql
    where = match.group("where")
    assert "'Reannotation'" in where
    assert "'Waiting'" in where and "'Running'" in where
    assert "'Completed'" not in where and "'Failed'" not in where and "'Cancelled'" not in where
    # Postgres stores the enum member NAMES, not their values.
    assert "'reannotation'" not in where and "'waiting'" not in where and "'running'" not in where
    assert not re.search(r"\bDROP\s+(?:TABLE|TYPE)\b", sql, re.IGNORECASE), sql
    assert not re.search(r"\bDELETE\s+FROM\b", sql, re.IGNORECASE), sql


def test_ac5_downgrade_drops_the_partial_unique_index(monkeypatch: pytest.MonkeyPatch):
    sql = _offline_sql(monkeypatch, "downgrade")

    assert re.search(rf"DROP INDEX (?:IF EXISTS )?\"?{INDEX_NAME}\"?", sql, re.IGNORECASE), sql
    assert not re.search(r"\bDROP\s+TABLE\b", sql, re.IGNORECASE), sql


def test_ac5_job_model_declares_the_partial_unique_index():
    indexes = {index.name: index for index in JobModel.__table__.indexes}  # type: ignore[attr-defined]
    assert INDEX_NAME in indexes, sorted(str(n) for n in indexes)
    index = indexes[INDEX_NAME]
    assert index.unique
    assert [c.name for c in index.columns] == ["type"]
    where = index.dialect_options["postgresql"]["where"]
    assert where is not None
    where_sql = _sql(where)
    assert "'Reannotation'" in where_sql
    assert "'Waiting'" in where_sql and "'Running'" in where_sql
    assert "'Completed'" not in where_sql
    # The existing single-running-annotation index is kept.
    assert "uq_jobs_single_running_annotation" in indexes


# ====================================================================================================================
# Phase 5 (review follow-ups, human-approved)
# ====================================================================================================================


# --- Route: the total is known before the job exists; a failure after create marks the job Failed --------------------
def test_p5_all_total_is_counted_before_the_job_is_created(route: RouteHarness):
    response = route.post(_all_body())

    assert response.status_code == 202, response.text
    assert route.jobs.events.index("count") < route.jobs.events.index("create")


def test_p5_request_time_is_read_before_the_job_is_created(route: RouteHarness):
    route.post(_all_body())

    assert route.jobs.events.index("database-now") < route.jobs.events.index("create")


def test_p5_counting_failure_creates_no_job_and_returns_a_generic_500(route: RouteHarness):
    route.texts.count_documents.side_effect = RuntimeError("SELECT count(documents.id) blew up")

    response = route.post(_all_body())

    assert response.status_code == 500
    assert response.json() == INTERNAL_ERROR.model_dump()
    route.assert_nothing_started()


def _failed_updates(route: RouteHarness) -> list[JobUpdateRequest]:
    return [
        c.args[0]
        for c in route.jobs.update.await_args_list
        if c.args[0].status == JobStatus.Failed and c.args[0].id == JOB_ID
    ]


def test_p5_start_failure_after_create_marks_the_job_failed_and_returns_a_generic_500(route: RouteHarness):
    route.start_reannotation.side_effect = RuntimeError("event loop closed at /srv/app.py")

    response = route.post(_ids_body(["d1", "d2"]))

    assert response.status_code == 500
    assert response.json() == INTERNAL_ERROR.model_dump()
    route.jobs.create.assert_awaited_once()
    assert len(_failed_updates(route)) == 1


def test_p5_total_update_failure_after_create_marks_the_job_failed(route: RouteHarness):
    """Agnostic: when the total is written by an ``update`` after create and that fails, the job ends Failed and the
    request fails with a generic 500. When the total goes in with ``create``, there is no such update to fail."""
    original = route.jobs.update.side_effect
    attempted: list[JobUpdateRequest] = []

    async def failing_total_update(request: JobUpdateRequest) -> Job:
        if request.total > 0:
            attempted.append(request)
            raise RuntimeError("UPDATE jobs SET total failed")
        return await original(request)

    route.jobs.update.side_effect = failing_total_update

    response = route.post(_ids_body(["d1", "d2"]))

    if attempted:
        assert response.status_code == 500
        assert response.json() == INTERNAL_ERROR.model_dump()
        assert len(_failed_updates(route)) == 1
        route.start_reannotation.assert_not_called()
    else:
        assert response.status_code == 202, response.text
        assert response.json()["total"] == 2


def test_p5_failure_to_mark_the_job_failed_still_returns_a_generic_500(route: RouteHarness):
    original = route.jobs.update.side_effect

    async def update(request: JobUpdateRequest) -> Job:
        if request.status == JobStatus.Failed:
            raise RuntimeError("could not mark failed")
        return await original(request)

    route.jobs.update.side_effect = update
    route.start_reannotation.side_effect = RuntimeError("boom")

    response = route.post(_ids_body(["d1"]))

    assert response.status_code == 500
    assert response.json() == INTERNAL_ERROR.model_dump()


def test_p5_event_publish_failure_still_returns_202_and_starts_the_enqueue(route: RouteHarness):
    route.redis.publish_message.side_effect = ConnectionError("redis down")

    response = route.post(_ids_body(["d1"]))

    assert response.status_code == 202, response.text
    route.start_reannotation.assert_called_once()
    assert _failed_updates(route) == []


def test_p5_all_with_no_stored_documents_returns_202_with_total_zero(monkeypatch: pytest.MonkeyPatch):
    harness = RouteHarness(monkeypatch, stored=set(), count=0)

    response = harness.post(_all_body())

    assert response.status_code == 202, response.text
    assert response.json()["total"] == 0
    harness.start_reannotation.assert_called_once()


# --- Route: only the single-active-reannotation unique index maps to 409 ----------------------------------------------
class _Diag:
    def __init__(self, constraint_name: str | None) -> None:
        self.constraint_name = constraint_name


class _PgError(Exception):
    def __init__(self, message: str, constraint_name: str | None) -> None:
        super().__init__(message)
        self.diag = _Diag(constraint_name)


def test_p5_unique_index_violation_by_constraint_name_returns_409(route: RouteHarness):
    orig = _PgError("duplicate key value violates unique constraint", INDEX_NAME)
    route.jobs.create.side_effect = IntegrityError("INSERT INTO jobs", {}, orig)

    response = route.post(_ids_body(["d1"]))

    body = _assert_error_detail(response, 409)
    assert INDEX_NAME not in body["detail"]
    route.start_reannotation.assert_not_called()


@pytest.mark.parametrize(
    "orig",
    [
        _PgError('null value in column "name" violates not-null constraint', None),
        _PgError("insert or update violates foreign key constraint", "fk_jobs_something"),
        Exception('duplicate key value violates unique constraint "jobs_pkey"'),
    ],
    ids=["not-null", "foreign-key", "other-unique"],
)
def test_p5_other_integrity_errors_are_a_generic_500(route: RouteHarness, orig: Exception):
    route.jobs.create.side_effect = IntegrityError("INSERT INTO jobs (name) VALUES ('x')", {}, orig)

    response = route.post(_ids_body(["d1"]))

    assert response.status_code == 500
    assert response.json() == INTERNAL_ERROR.model_dump()
    route.start_reannotation.assert_not_called()
    route.redis.publish_message.assert_not_awaited()


@pytest.mark.anyio
async def test_p5_job_repository_create_rolls_back_and_reraises_integrity_errors():
    session = MagicMock(name="AsyncSession")
    session.add = MagicMock()
    session.commit = AsyncMock(side_effect=IntegrityError("INSERT INTO jobs", {}, Exception(INDEX_NAME)))
    session.rollback = AsyncMock()
    session.refresh = AsyncMock()

    with pytest.raises(IntegrityError):
        await JobRepository(session).create(  # type: ignore[arg-type]
            JobCreateRequest(name="Reannotation", type_=JobType.Reannotation), "admin-1"
        )

    session.rollback.assert_awaited_once()


# --- Request model: strict `all`, explicit null for the unused mode, id length ----------------------------------------
@pytest.mark.parametrize("value", ["true", "True", 1, "1", "yes", "on", 0, False, "false"])
def test_p5_all_must_be_the_json_literal_true(route: RouteHarness, value: Any):
    response = route.post({"all": value, "reason": "other"})

    payload = _assert_error_detail(response, 422)
    assert payload["reason"] == "validation_error"
    route.assert_nothing_started()


@pytest.mark.parametrize("value", ["true", 1, "yes", "on", 0, False])
def test_p5_reannotate_request_model_all_is_strict(value: Any):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        _schemas().ReannotateRequest.model_validate({"all": value, "reason": "other"})


@pytest.mark.parametrize(
    "body",
    [
        {"document_ids": None, "all": True, "reason": "other"},
        {"document_ids": ["d1"], "all": None, "reason": "other"},
    ],
    ids=["ids-null-with-all", "all-null-with-ids"],
)
def test_p5_explicit_null_for_the_unused_selection_is_accepted(route: RouteHarness, body: dict[str, Any]):
    response = route.post(body)

    assert response.status_code == 202, response.text


@pytest.mark.parametrize("bad_id", ["", "x" * 256], ids=["empty", "256-chars"])
def test_p5_document_ids_must_be_1_to_255_chars(route: RouteHarness, bad_id: str):
    response = route.post(_ids_body(["d1", bad_id]))

    _assert_error_detail(response, 422)
    route.assert_nothing_started()


def test_p5_a_255_char_document_id_is_accepted(monkeypatch: pytest.MonkeyPatch):
    long_id = "x" * 255
    harness = RouteHarness(monkeypatch, stored={long_id})

    response = harness.post(_ids_body([long_id]))

    assert response.status_code == 202, response.text


# --- Repository: the database clock -----------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_p5_database_now_reads_now_from_postgres():
    session = RecordingSession([(DB_NOW,)])

    now = await TextRepository(session).database_now()  # type: ignore[arg-type]

    assert now == DB_NOW
    (sql,) = session.statements
    assert re.search(r"\bnow\(\)", sql, re.IGNORECASE), sql


# --- Enqueue: sorted id slices, cancellation, failure logging, default Redis client -----------------------------------
@pytest.mark.anyio
async def test_p5_ids_are_sorted_and_read_one_page_slice_at_a_time(monkeypatch: pytest.MonkeyPatch):
    store = FakeTextStore(DOCS)
    module, _ = _install(monkeypatch, store, _job())
    queue = FakeQueue()

    await _enqueue(module, _job(), ["d5", "d3", "d1", "d4"], queue, page_size=2)

    assert [c["document_ids"] for c in store.calls if c["document_ids"]] == [["d1", "d3"], ["d4", "d5"]]
    by_id = {d.id: d for d in DOCS}
    assert queue.messages() == [*(_file_message(by_id[i]) for i in ["d1", "d3", "d4", "d5"]), _completed_message()]


@pytest.mark.anyio
async def test_p5_a_slice_of_deleted_documents_does_not_stop_the_enqueue(monkeypatch: pytest.MonkeyPatch):
    store = FakeTextStore(DOCS)
    module, _ = _install(monkeypatch, store, _job())
    queue = FakeQueue()

    await _enqueue(module, _job(), ["a-gone", "b-gone", "d3"], queue, page_size=2)

    by_id = {d.id: d for d in DOCS}
    assert queue.messages() == [_file_message(by_id["d3"]), _completed_message()]


class BlockingTextStore(FakeTextStore):
    def __init__(self) -> None:
        super().__init__(DOCS)
        self.entered = asyncio.Event()

    async def reannotation_documents(self, **kwargs: Any) -> list[tuple[str, str, str]]:
        self.entered.set()
        await asyncio.Event().wait()  # blocks until cancelled
        return []


@pytest.mark.anyio
async def test_p5_cancelled_enqueue_marks_the_job_failed_and_reraises(monkeypatch: pytest.MonkeyPatch):
    store = BlockingTextStore()
    module, updates = _install(monkeypatch, store, _job())
    queue = FakeQueue()

    task = asyncio.create_task(
        module.enqueue_reannotation(
            _job(), None, requested_at=REQUESTED_AT, session_factory=Sessions(), redis_client=queue, page_size=2
        )
    )
    await asyncio.wait_for(store.entered.wait(), timeout=5)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert [u.status for u in updates.updates if u.status is not None] == [JobStatus.Failed]
    assert JobStatus.Completed.value not in [m["status"] for m in queue.messages()]


@pytest.mark.anyio
async def test_p5_publish_failure_after_marking_failed_is_logged_as_a_publish_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    store = FakeTextStore(DOCS)
    module, updates = _install(monkeypatch, store, _job())
    updates.publish_event.side_effect = ConnectionError("redis down")

    with caplog.at_level(logging.ERROR):
        await _enqueue(module, _job(), None, FakeQueue(fail_on_write=1))  # does not raise

    assert [u.status for u in updates.updates if u.status is not None] == [JobStatus.Failed]
    messages = [r.getMessage().lower() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("publish" in m or "event" in m for m in messages), messages


@pytest.mark.anyio
async def test_p5_db_failure_while_marking_failed_is_logged_and_not_raised(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    store = FakeTextStore(DOCS)
    module = _reannotation()
    publish = AsyncMock(return_value=1)
    repository = MagicMock(name="JobRepository()")
    repository.update = AsyncMock(side_effect=ConnectionError("postgres down"))
    monkeypatch.setattr(module, "TextRepository", store.factory)
    monkeypatch.setattr(module, "JobRepository", lambda _s: repository)
    monkeypatch.setattr(module, "publish_event", publish)

    with caplog.at_level(logging.ERROR):
        await _enqueue(module, _job(), None, FakeQueue(fail_on_write=1))  # does not raise

    repository.update.assert_awaited()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR and r.name.startswith("lang3s.services")]
    assert len(errors) >= 2, [r.getMessage() for r in errors]  # the enqueue failure and the failed-status failure


@pytest.mark.anyio
async def test_p5_default_redis_client_is_opened_when_none_is_given(monkeypatch: pytest.MonkeyPatch):
    store = FakeTextStore(DOCS)
    module, _ = _install(monkeypatch, store, _job())
    queue = FakeQueue()
    opened: list[str] = []

    class FakeRedisAsyncClient:
        async def __aenter__(self) -> FakeQueue:
            opened.append("enter")
            return queue

        async def __aexit__(self, *_exc: Any) -> None:
            opened.append("exit")

    monkeypatch.setattr(module, "RedisAsyncClient", FakeRedisAsyncClient)

    await module.enqueue_reannotation(
        _job(), ["d2"], requested_at=REQUESTED_AT, session_factory=Sessions(), page_size=2
    )

    by_id = {d.id: d for d in DOCS}
    assert queue.messages() == [_file_message(by_id["d2"]), _completed_message()]
    assert opened == ["enter", "exit"]


# --- Migration 0005 is idempotent -------------------------------------------------------------------------------------
def test_p5_upgrade_creates_the_index_if_not_exists(monkeypatch: pytest.MonkeyPatch):
    sql = _offline_sql(monkeypatch, "upgrade")

    assert re.search(rf"CREATE UNIQUE INDEX IF NOT EXISTS \"?{INDEX_NAME}\"? ON", sql, re.IGNORECASE), sql


def test_p5_downgrade_drops_the_index_if_exists(monkeypatch: pytest.MonkeyPatch):
    sql = _offline_sql(monkeypatch, "downgrade")

    assert re.search(rf"DROP INDEX IF EXISTS \"?{INDEX_NAME}\"?", sql, re.IGNORECASE), sql


def test_p5_full_offline_chain_from_base_to_head_runs_and_0005_is_idempotent(monkeypatch: pytest.MonkeyPatch):
    """0001/0002 build the jobs table from the current model metadata, which already declares the index; 0005 must not
    fail when the index exists, so the chain base:head works on a fresh database."""
    from lang3s.services.db import import_models

    import_models()
    script = _script()
    revisions = list(reversed(list(script.walk_revisions("base", "heads"))))
    # Story 082 adds 0006_add_topics_table on top, so 0005 is in the chain rather than the head.
    assert NEW_REVISION in {rev.revision for rev in revisions}
    monkeypatch.setattr(alembic.context, "is_offline_mode", lambda: True)
    buf = io.StringIO()
    ctx = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": buf, "literal_binds": True},
    )
    emitted: dict[str, str] = {}
    with Operations.context(ctx):
        for rev in revisions:
            start = buf.tell()
            rev.module.upgrade()
            emitted[rev.revision] = " ".join(buf.getvalue()[start:].split())

    assert INDEX_NAME in emitted[NEW_REVISION]
    for statement in re.findall(rf"CREATE UNIQUE INDEX[^;]*{INDEX_NAME}[^;]*", emitted[NEW_REVISION]):
        assert re.match(r"CREATE UNIQUE INDEX IF NOT EXISTS\b", statement, re.IGNORECASE), statement


# --- /job guards: reannotation jobs only come from /documents/reannotate ----------------------------------------------
_JOB_CLAIMS = {"job": ["list", "get", "delete", "create"]}
OWNER = AuthedUser(user_id="owner-1", role="dataLoader", permissions=_JOB_CLAIMS)
JOB_ADMIN = AuthedUser(user_id="admin-1", role="admin", permissions=_JOB_CLAIMS)


def _jobs_client(user: AuthedUser, repo: Any, redis: Any) -> TestClient:
    from lang3s.services.domain.job.router import jobs_router

    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):  # pyright: ignore[reportUnusedFunction]
        return await global_coded_exception_handler(request, exc)

    app.include_router(jobs_router)
    app.dependency_overrides[require_auth] = lambda: user
    app.dependency_overrides[get_jobs_repository] = lambda: repo
    app.dependency_overrides[get_redis_client] = lambda: redis
    return TestClient(app, raise_server_exceptions=False)


def _jobs_mocks(job: Job | None = None) -> tuple[AsyncMock, AsyncMock]:
    repo = AsyncMock()
    if job is not None:
        repo.get.return_value = job
        repo.update.return_value = job
        repo.create.return_value = job
    redis = AsyncMock()
    redis.publish_message = AsyncMock(return_value=1)
    return repo, redis


@pytest.mark.parametrize("user", [OWNER, JOB_ADMIN], ids=["owner", "admin"])
def test_p5_post_job_rejects_reannotation_jobs(user: AuthedUser):
    repo, redis = _jobs_mocks(_job())

    response = _jobs_client(user, repo, redis).post("/job", json={"name": "sneaky", "type_": "reannotation"})

    _assert_error_detail(response, 403)
    repo.create.assert_not_awaited()
    redis.publish_message.assert_not_awaited()


def test_p5_post_job_still_creates_annotation_jobs():
    repo, redis = _jobs_mocks(_job(type_=JobType.Annotation, user_id="owner-1"))

    response = _jobs_client(OWNER, repo, redis).post("/job", json={"name": "upload", "type_": "annotation"})

    assert response.status_code == 201, response.text
    repo.create.assert_awaited_once()


@pytest.mark.parametrize(
    "payload",
    [
        {"id": JOB_ID, "total": 5},
        {"id": JOB_ID, "completed": 5},
        {"id": JOB_ID, "failed": 1},
        {"id": JOB_ID, "status": "completed"},
        {"id": JOB_ID, "status": "running"},
        {"id": JOB_ID, "status": "failed"},
    ],
    ids=["total", "completed", "failed", "status-completed", "status-running", "status-failed"],
)
def test_p5_put_job_owner_cannot_change_progress_or_status_of_a_reannotation_job(payload: dict[str, Any]):
    repo, redis = _jobs_mocks(_job(user_id="owner-1", status=JobStatus.Running))

    response = _jobs_client(OWNER, repo, redis).put("/job", json=payload)

    _assert_error_detail(response, 403)
    repo.update.assert_not_awaited()


def test_p5_put_job_owner_may_cancel_a_reannotation_job():
    job = _job(user_id="owner-1", status=JobStatus.Running)
    repo, redis = _jobs_mocks(job)
    repo.update.return_value = job.model_copy(update={"status": JobStatus.Cancelled})

    response = _jobs_client(OWNER, repo, redis).put("/job", json={"id": JOB_ID, "status": "cancelled"})

    assert response.status_code == 200, response.text
    repo.update.assert_awaited_once()


def test_p5_put_job_admin_may_update_a_reannotation_job():
    repo, redis = _jobs_mocks(_job(user_id="owner-1", status=JobStatus.Running))

    response = _jobs_client(JOB_ADMIN, repo, redis).put("/job", json={"id": JOB_ID, "completed": 1})

    assert response.status_code == 200, response.text


class _RequestSession:
    """The request's ``AsyncSession``: after a failed statement it raises ``PendingRollbackError`` until rolled back."""

    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.pending = False
        self.rollback = AsyncMock(side_effect=self._rollback)

    async def _rollback(self) -> None:
        self.events.append("rollback")
        self.pending = False

    def fail(self) -> None:
        self.pending = True

    def check(self) -> None:
        if self.pending:
            raise PendingRollbackError("This Session's transaction has been rolled back due to a previous exception")


def test_p5_db_error_after_create_rolls_back_the_session_before_marking_the_job_failed(route: RouteHarness):
    """A DB error after ``create`` leaves the request session needing a rollback. The route rolls it back, then marks
    the job Failed, and answers a generic 500. Agnostic about where the failure happens: the first non-Failed
    ``update`` after create (the total) when there is one, otherwise ``start_reannotation``."""
    events = route.jobs.events
    session = _RequestSession(events)
    route.jobs._session = session  # pyright: ignore[reportAttributeAccessIssue]
    route.jobs.session = session  # pyright: ignore[reportAttributeAccessIssue]
    route.jobs.rollback = AsyncMock(side_effect=session._rollback)  # pyright: ignore[reportAttributeAccessIssue]
    original = route.jobs.update.side_effect
    failed_once: list[str] = []

    def db_error() -> OperationalError:
        failed_once.append("failed")
        session.fail()
        return OperationalError("UPDATE jobs SET total=...", {}, Exception("server closed the connection"))

    async def update(request: JobUpdateRequest) -> Job:
        session.check()
        if request.status != JobStatus.Failed and not failed_once:
            raise db_error()
        job = await original(request)
        if request.status == JobStatus.Failed:
            events.append("failed-update")
        return job

    def start(*_a: Any, **_kw: Any) -> None:
        if not failed_once:
            raise db_error()

    route.jobs.update.side_effect = update
    route.start_reannotation.side_effect = start

    client = route.client()
    client.app.dependency_overrides[get_db_session] = lambda: session  # pyright: ignore[reportAttributeAccessIssue]
    response = client.post(URL, json=_ids_body(["d1", "d2"]))

    assert failed_once, "no database step after create was reached"
    assert response.status_code == 500
    assert response.json() == INTERNAL_ERROR.model_dump()
    assert "failed-update" in events, events
    assert events.index("rollback") < events.index("failed-update"), events
    assert route.jobs.job is not None and route.jobs.job.status == JobStatus.Failed
