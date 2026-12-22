"""Story 100-delete-all-documents-endpoint: an admin-only endpoint that deletes every document.

Interface under test (agreed design, human-approved):

- ``lang3s.services.common.permissions``: ``DocumentPermissions.delete_all = PermissionAction("document",
  "delete-all")``, granted (frontend ``permissions.ts``) to the ``admin`` role only. See ``test_permissions.py``.
- ``JobRepository.count_active() -> int``: the number of jobs of ANY type whose status is Waiting or Running.
- ``TextRepository.delete_all_documents() -> int``: SQLAlchemy expression-API deletes of every row of
  ``sentence_topics``, ``topics``, ``text_annotations``, ``texts`` and ``documents`` (``topics`` has no FK to
  ``documents``, so it is deleted explicitly), then a commit; returns the ``rowcount`` of the ``documents`` delete (no
  separate ``SELECT count``). On a database error it rolls back and re-raises. Jobs, metadata and ontology tables are
  never touched.
- New module ``lang3s.services.domain.analytics.cleanup``: ``clear_analytics_data(root: Path) -> None`` removes every
  entry under ``root`` (files, ``CURRENT``, ``gen-*`` directories, ``_staging``, hidden ``.topics-*`` directories,
  symlinks, without following them) and keeps ``root`` itself; ``CURRENT`` is removed before any other entry; a
  missing ``root`` is a no-op.
- ``lang3s.services.domain.text.schemas.DocumentsDeleteAllResponse`` with ``deleted: int``.
- ``lang3s.services.domain.text.router.documents_router``: ``DELETE /documents`` (path ``""``), operation id
  ``documentsDeleteAll``, 200, ``DocumentsDeleteAllResponse``, documented 401/403/409 ``ErrorDetail`` responses.
  Dependencies: ``require_auth``, ``job.router.get_jobs_repository``, ``text.router.get_text_repository`` and
  ``deps.get_redis_client``. ``clear_analytics_data`` is imported into the router module and called with
  ``config.analytics_data_dir``.
- Handler order: ``Permissions.document.delete_all`` (403; nothing touched, lock not acquired) -> ``lock =
  redis.lock(ANALYTICS_LOCK_KEY, timeout=LOCK_TIMEOUT, blocking_timeout=0)``; ``await lock.acquire(blocking=False)``
  false -> 409 ``ConflictException("Another analytics update or document delete is running")`` -> ``await
  jobs.count_active() > 0`` -> 409 (lock released) -> ``deleted = await
  texts.delete_all_documents()`` (a failure re-raises: generic 500, analytics untouched, lock released) ->
  ``await asyncio.to_thread(clear_analytics_data, config.analytics_data_dir)`` (off the event loop; a failure: logged,
  generic 500) -> the lock is released in a ``finally`` on every path; a failing ``lock.release()`` is logged and never
  replaces the response -> 200 ``{"deleted": n}``. The lock is held while rows and files are deleted.

Postgres and Redis are mocked; analytics files live under ``tmp_path``. No models, GPU or network are used.
"""

import importlib
import logging
import os
import threading
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError
from sqlalchemy.sql.dml import Delete
from sqlalchemy.sql.elements import ClauseElement, TextClause
from sqlalchemy.sql.selectable import Select

from lang3s.core import config
from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler, validation_exception_handler
from lang3s.services.common.db import get_db_session
from lang3s.services.common.deps import get_redis_client
from lang3s.services.common.errors import INTERNAL_ERROR, UnhandledExceptionMiddleware
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics.rebuild import ANALYTICS_LOCK_KEY, LOCK_TIMEOUT
from lang3s.services.domain.job.repository import JobRepository
from lang3s.services.domain.job.router import get_jobs_repository
from lang3s.services.domain.text import router as text_router_module
from lang3s.services.domain.text.repository import TextRepository

URL = "/documents"
SCHEMAS_MODULE = "lang3s.services.domain.text.schemas"
CLEANUP_MODULE = "lang3s.services.domain.analytics.cleanup"

LOCK_HELD_MESSAGE = "Another analytics update or document delete is running"
DELETED_TABLES = {
    "kb_entity_mentions",
    "kb_entity_aliases",
    "kb_entities",
    "sentence_topics",
    "topics",
    "text_annotations",
    "texts",
    "documents",
}
UNTOUCHED_TABLES = {"jobs", "global_metadata", "ontology", "annotation_ontology_mappings"}

# The JWT `permissions` claim better-auth issues for each role (frontend `permissions.ts`), with story 100's grant.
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
        "document": ["reannotate", "delete-all"],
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


def _cleanup() -> ModuleType:
    return importlib.import_module(CLEANUP_MODULE)


def _documents_router() -> APIRouter:
    router = getattr(text_router_module, "documents_router", None)
    assert isinstance(router, APIRouter), "lang3s.services.domain.text.router.documents_router is missing"
    return router


def _assert_error_detail(response: Any, code: int) -> dict[str, Any]:
    assert response.status_code == code, response.text
    body = response.json()
    assert body["code"] == code
    assert isinstance(body["detail"], str) and body["detail"]
    assert set(body) <= {"detail", "code", "reason"}, body
    assert "Traceback" not in body["detail"]
    return body


# ====================================================================================================================
# Route harness: a fake lock, fake job and text repositories, and a recorded clear_analytics_data
# ====================================================================================================================
class FakeLock:
    """Mocked redis-py async ``Lock``: records whether it is held while the deletes run."""

    def __init__(self, events: list[str], acquired: bool = True) -> None:
        self.events = events
        self.held = False
        self._acquired = acquired
        self.acquire = AsyncMock(side_effect=self._acquire)
        self.release = AsyncMock(side_effect=self._release)
        self.extend = AsyncMock(return_value=True)
        self.reacquire = AsyncMock(return_value=True)

    async def _acquire(self, *_a: Any, **_kw: Any) -> bool:
        self.events.append("acquire")
        self.held = self._acquired
        return self._acquired

    async def _release(self, *_a: Any, **_kw: Any) -> None:
        self.events.append("release")
        self.held = False


class FakeJobs:
    """Mocked ``JobRepository``: only ``count_active`` may be used; nothing may be created, updated or deleted."""

    def __init__(self, events: list[str], active: int = 0) -> None:
        self.events = events
        self.active = active
        self.count_active = AsyncMock(side_effect=self._count_active)
        self.get_active_count = AsyncMock(return_value=0)
        self.get_running_count = AsyncMock(return_value=0)
        self.create = AsyncMock()
        self.update = AsyncMock()
        self.delete = AsyncMock()

    async def _count_active(self, *_a: Any, **_kw: Any) -> int:
        self.events.append("count-active")
        return self.active


class FakeTexts:
    """Mocked ``TextRepository``: ``delete_all_documents`` records whether the analytics lock is held."""

    def __init__(self, events: list[str], lock: FakeLock, deleted: int = 7) -> None:
        self.events = events
        self.lock = lock
        self.deleted = deleted
        self.lock_held_during_delete: bool | None = None
        self.delete_all_documents = AsyncMock(side_effect=self._delete_all)

    async def _delete_all(self, *_a: Any, **_kw: Any) -> int:
        self.events.append("delete-rows")
        self.lock_held_during_delete = self.lock.held
        return self.deleted


class RouteHarness:
    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        *,
        active: int = 0,
        lock_free: bool = True,
        deleted: int = 7,
        real_cleanup: bool = False,
    ) -> None:
        monkeypatch.setattr(config, "root_dir", tmp_path)
        self.events: list[str] = []
        self.lock = FakeLock(self.events, acquired=lock_free)
        self.jobs = FakeJobs(self.events, active)
        self.texts = FakeTexts(self.events, self.lock, deleted)
        self.redis = MagicMock(name="redis")
        self.redis.lock = MagicMock(name="redis.lock", return_value=self.lock)
        self.redis.publish_message = AsyncMock(return_value=1)
        self.redis.enqueue = AsyncMock(return_value=1)
        self.redis.enqueue_many = AsyncMock(return_value=1)
        self.lock_held_during_clear: bool | None = None
        self.clear_analytics_data = MagicMock(name="clear_analytics_data", side_effect=self._clear)
        self._real_clear: Any = None
        if real_cleanup:
            self._real_clear = _cleanup().clear_analytics_data
        monkeypatch.setattr(text_router_module, "clear_analytics_data", self.clear_analytics_data, raising=False)

    def _clear(self, root: Path, *_a: Any, **_kw: Any) -> None:
        self.events.append("clear-files")
        self.lock_held_during_clear = self.lock.held
        if self._real_clear is not None:
            self._real_clear(root)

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
        app.dependency_overrides[text_router_module.get_text_repository] = lambda: self.texts
        app.dependency_overrides[get_redis_client] = lambda: self.redis
        app.dependency_overrides[get_db_session] = lambda: MagicMock(name="AsyncSession")
        return TestClient(app, raise_server_exceptions=False)

    def delete(self, user: AuthedUser | None = ADMIN, **kwargs: Any) -> Any:
        return self.client(user).delete(URL, **kwargs)

    def assert_nothing_deleted(self) -> None:
        self.texts.delete_all_documents.assert_not_awaited()
        self.clear_analytics_data.assert_not_called()
        self.jobs.create.assert_not_awaited()
        self.jobs.update.assert_not_awaited()
        self.jobs.delete.assert_not_awaited()

    def assert_lock_untouched(self) -> None:
        self.redis.lock.assert_not_called()
        self.lock.acquire.assert_not_awaited()
        self.lock.release.assert_not_awaited()


@pytest.fixture
def route(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> RouteHarness:
    return RouteHarness(monkeypatch, tmp_path)


def _populate_analytics(root: Path, outside: Path | None = None) -> None:
    """Lay out an analytics directory like a live one: CURRENT, generations, staging, topic scratch and symlinks."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "CURRENT").write_text("gen-0002\n")
    for gen in ("gen-0001", "gen-0002"):
        part = root / gen / "annotations" / "job-3"
        part.mkdir(parents=True)
        (part / "part-0.parquet").write_bytes(b"PAR1")
        (root / gen / "documents.parquet").write_bytes(b"PAR1")
    staging = root / "_staging" / "job_id=9"
    staging.mkdir(parents=True)
    (staging / "batch-1.parquet").write_bytes(b"PAR1")
    hidden = root / ".topics-abc123"
    hidden.mkdir()
    (hidden / "topics.parquet").write_bytes(b"PAR1")
    (root / ".hidden-file").write_text("x")
    (root / "stray.tmp").write_text("x")
    (root / "broken-link").symlink_to(root / "does-not-exist")
    # A generation's topics link to a hidden scratch directory, as the topic rebuild lays them out.
    nested_topics = root / "gen-0002" / ".topics-5f1c2e7a"
    nested_topics.mkdir()
    (nested_topics / "topics.parquet").write_bytes(b"PAR1")
    (root / "gen-0002" / "topics").symlink_to(nested_topics, target_is_directory=True)
    if outside is not None:
        (root / "linked-dir").symlink_to(outside, target_is_directory=True)
        (root / "linked-file").symlink_to(outside / "keep.txt")
        (root / "gen-0001" / "linked-outside").symlink_to(outside, target_is_directory=True)
        (root / "gen-0001" / "annotations" / "outside-file").symlink_to(outside / "nested" / "also-keep.txt")


def _make_outside(tmp_path: Path) -> Path:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep me")
    (outside / "nested").mkdir()
    (outside / "nested" / "also-keep.txt").write_text("keep me too")
    return outside


def _entries(root: Path) -> list[str]:
    return sorted(os.listdir(root))


# ====================================================================================================================
# AC2: DELETE /documents deletes every document row and every analytics file, then returns the count
# ====================================================================================================================
def test_ac2_delete_all_returns_200_with_the_number_of_documents_deleted(route: RouteHarness):
    response = route.delete()

    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": 7}
    route.texts.delete_all_documents.assert_awaited_once()


def test_ac2_delete_all_clears_the_configured_analytics_data_dir(route: RouteHarness, tmp_path: Path):
    route.delete()

    route.clear_analytics_data.assert_called_once()
    args, kwargs = route.clear_analytics_data.call_args
    root = args[0] if args else kwargs["root"]
    assert Path(root) == config.analytics_data_dir
    assert Path(root) == tmp_path / "analytics"


def test_ac2_rows_are_deleted_before_the_analytics_files(route: RouteHarness):
    route.delete()

    assert route.events.index("delete-rows") < route.events.index("clear-files")


@pytest.mark.parametrize("deleted", [0, 1, 12_345])
def test_ac2_reports_the_repository_count_including_zero(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, deleted: int):
    harness = RouteHarness(monkeypatch, tmp_path, deleted=deleted)

    response = harness.delete()

    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": deleted}
    # Even with no documents left, stale analytics files are still cleared.
    harness.clear_analytics_data.assert_called_once()


def test_ac2_jobs_are_left_unchanged(route: RouteHarness):
    route.delete()

    route.jobs.create.assert_not_awaited()
    route.jobs.update.assert_not_awaited()
    route.jobs.delete.assert_not_awaited()


def test_ac2_route_removes_the_analytics_files_on_disk(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    harness = RouteHarness(monkeypatch, tmp_path, real_cleanup=True)
    root = config.analytics_data_dir
    _populate_analytics(root)

    response = harness.delete()

    assert response.status_code == 200, response.text
    assert root.is_dir()
    assert _entries(root) == []


def test_ac2_response_schema_has_an_integer_deleted_field():
    model = getattr(_schemas(), "DocumentsDeleteAllResponse")

    assert model.model_validate({"deleted": 3}).deleted == 3
    assert model(deleted=0).model_dump() == {"deleted": 0}
    assert set(model.model_fields) == {"deleted"}
    assert model.model_fields["deleted"].annotation is int


def test_ac2_route_is_in_the_app_openapi():
    spec = main_app.openapi()
    assert URL in spec["paths"], "/documents is not registered in the main app"
    assert "delete" in spec["paths"][URL], "DELETE /documents is not registered in the main app"
    operation = spec["paths"][URL]["delete"]
    assert operation["operationId"] == "documentsDeleteAll"
    responses = operation["responses"]
    assert "200" in responses
    assert responses["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/DocumentsDeleteAllResponse")
    for code in ("401", "403", "409"):
        assert code in responses, f"missing {code} response"
        assert responses[code]["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorDetail")
    assert "requestBody" not in operation


def test_ac2_reannotate_route_is_still_registered():
    spec = main_app.openapi()
    assert spec["paths"]["/documents/reannotate"]["post"]["operationId"] == "documentsReannotate"


# ====================================================================================================================
# AC3: without document:delete-all 403, without a valid token 401; nothing is deleted
# ====================================================================================================================
def test_ac3_admin_with_delete_all_claim_may_delete(route: RouteHarness):
    response = route.delete(user=ADMIN)

    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "user",
    [
        AuthedUser(user_id="u1", role="user", permissions=ROLE_CLAIMS["user"]),
        AuthedUser(user_id="u2", role="analyst", permissions=ROLE_CLAIMS["analyst"]),
        AuthedUser(user_id="u3", role="modeller", permissions=ROLE_CLAIMS["modeller"]),
        AuthedUser(user_id="u4", role="dataLoader", permissions=ROLE_CLAIMS["dataLoader"]),
        # The role name alone grants nothing: the JWT claim is what is checked.
        AuthedUser(user_id="u5", role="admin", permissions={**ROLE_CLAIMS["admin"], "document": ["reannotate"]}),
        AuthedUser(user_id="u6", role="admin", permissions={"documents": ["delete-all"]}),
        AuthedUser(user_id="u7", role="admin", permissions={"document": ["delete"], "analytics": ["rebuild"]}),
    ],
    ids=[
        "user",
        "analyst",
        "modeller",
        "dataLoader",
        "admin-without-claim",
        "wrong-category",
        "other-claims",
    ],
)
def test_ac3_users_without_document_delete_all_get_403_and_nothing_is_deleted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, user: AuthedUser
):
    # An active job and a held lock too: the permission check comes first.
    harness = RouteHarness(monkeypatch, tmp_path, active=1, lock_free=False)

    response = harness.delete(user=user)

    _assert_error_detail(response, 403)
    harness.assert_nothing_deleted()
    harness.assert_lock_untouched()
    harness.jobs.count_active.assert_not_awaited()


def test_ac3_forbidden_request_leaves_analytics_files_on_disk(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    harness = RouteHarness(monkeypatch, tmp_path, real_cleanup=True)
    root = config.analytics_data_dir
    _populate_analytics(root)
    before = _entries(root)
    analyst = AuthedUser(user_id="u2", role="analyst", permissions=ROLE_CLAIMS["analyst"])

    response = harness.delete(user=analyst)

    _assert_error_detail(response, 403)
    assert _entries(root) == before


def test_ac3_request_without_jwt_gets_401_and_nothing_is_deleted(route: RouteHarness):
    response = route.delete(user=None)

    _assert_error_detail(response, 401)
    route.assert_nothing_deleted()
    route.assert_lock_untouched()
    route.jobs.count_active.assert_not_awaited()


def test_ac3_request_with_invalid_jwt_gets_401_and_nothing_is_deleted(route: RouteHarness):
    response = route.delete(user=None, headers={"Authorization": "Bearer not-a-jwt"})

    _assert_error_detail(response, 401)
    route.assert_nothing_deleted()
    route.assert_lock_untouched()
    route.jobs.count_active.assert_not_awaited()


# ====================================================================================================================
# AC4: 409 while a job is pending or running, or the analytics lock is held; the lock is held while deleting
# ====================================================================================================================
def test_ac4_takes_the_analytics_snapshot_lock_without_blocking(route: RouteHarness):
    route.delete()

    route.redis.lock.assert_called_once()
    args, kwargs = route.redis.lock.call_args
    assert (args[0] if args else kwargs["name"]) == ANALYTICS_LOCK_KEY
    assert kwargs.get("timeout", args[1] if len(args) > 1 else None) == LOCK_TIMEOUT
    assert kwargs.get("blocking_timeout") == 0
    route.lock.acquire.assert_awaited_once()
    assert route.lock.acquire.await_args.kwargs.get("blocking") is False


def test_ac4_lock_held_by_a_rebuild_or_publish_returns_409_and_nothing_is_deleted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    harness = RouteHarness(monkeypatch, tmp_path, lock_free=False)

    response = harness.delete()

    body = _assert_error_detail(response, 409)
    assert body["detail"] == LOCK_HELD_MESSAGE
    harness.assert_nothing_deleted()
    # The lock belongs to someone else: it is never released by this request.
    harness.lock.release.assert_not_awaited()


@pytest.mark.parametrize("active", [1, 5])
def test_ac4_pending_or_running_job_returns_409_and_nothing_is_deleted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, active: int
):
    harness = RouteHarness(monkeypatch, tmp_path, active=active)

    response = harness.delete()

    _assert_error_detail(response, 409)
    harness.assert_nothing_deleted()
    harness.jobs.count_active.assert_awaited_once()
    # The lock was acquired for the check, so it is released again.
    harness.lock.release.assert_awaited_once()
    assert not harness.lock.held


def test_ac4_active_jobs_of_any_type_are_counted(route: RouteHarness):
    route.delete()

    route.jobs.count_active.assert_awaited_once()
    assert route.jobs.count_active.await_args == call()


def test_ac4_active_jobs_are_checked_after_taking_the_lock_and_before_deleting(route: RouteHarness):
    route.delete()

    assert route.events.index("acquire") < route.events.index("count-active") < route.events.index("delete-rows")


def test_ac4_conflict_with_active_job_leaves_analytics_files_on_disk(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    harness = RouteHarness(monkeypatch, tmp_path, active=1, real_cleanup=True)
    root = config.analytics_data_dir
    _populate_analytics(root)
    before = _entries(root)

    response = harness.delete()

    _assert_error_detail(response, 409)
    assert _entries(root) == before


def test_ac4_lock_is_held_while_rows_and_files_are_deleted(route: RouteHarness):
    response = route.delete()

    assert response.status_code == 200, response.text
    assert route.texts.lock_held_during_delete is True
    assert route.lock_held_during_clear is True


def test_ac4_lock_is_released_once_after_a_successful_delete(route: RouteHarness):
    route.delete()

    route.lock.release.assert_awaited_once()
    assert route.events[-1] == "release"
    assert not route.lock.held


def test_ac4_active_job_count_failure_returns_a_generic_500_and_releases_the_lock(route: RouteHarness):
    route.jobs.count_active.side_effect = RuntimeError("SELECT count(jobs.id) FROM jobs blew up")

    response = route.delete()

    assert response.status_code == 500
    assert response.json() == INTERNAL_ERROR.model_dump()
    route.assert_nothing_deleted()
    route.lock.release.assert_awaited_once()


# ====================================================================================================================
# AC5: a database failure rolls back, removes no analytics files and returns a generic error
# ====================================================================================================================
def test_ac5_row_delete_failure_returns_a_generic_500_and_keeps_analytics(route: RouteHarness):
    route.texts.delete_all_documents.side_effect = OperationalError(
        "DELETE FROM documents", {}, Exception("connection to postgres://secret@db lost")
    )

    response = route.delete()

    assert response.status_code == 500
    assert response.json() == INTERNAL_ERROR.model_dump()
    assert "DELETE" not in response.text and "secret" not in response.text
    route.clear_analytics_data.assert_not_called()
    route.lock.release.assert_awaited_once()


def test_ac5_row_delete_failure_leaves_analytics_files_on_disk(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    harness = RouteHarness(monkeypatch, tmp_path, real_cleanup=True)
    harness.texts.delete_all_documents.side_effect = RuntimeError("rollback at /srv/app/repository.py")
    root = config.analytics_data_dir
    _populate_analytics(root)
    before = _entries(root)

    response = harness.delete()

    assert response.status_code == 500
    assert response.json() == INTERNAL_ERROR.model_dump()
    assert _entries(root) == before
    assert (root / "gen-0002" / "documents.parquet").exists()


def test_ac5_analytics_cleanup_failure_returns_a_generic_500_and_releases_the_lock(route: RouteHarness):
    route.clear_analytics_data.side_effect = PermissionError("[Errno 13] Permission denied: '/srv/analytics/gen-1'")

    response = route.delete()

    assert response.status_code == 500
    assert response.json() == INTERNAL_ERROR.model_dump()
    assert "/srv" not in response.text
    route.texts.delete_all_documents.assert_awaited_once()
    route.lock.release.assert_awaited_once()


def _router_errors(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == text_router_module.__name__ and r.levelno >= logging.ERROR]


def test_ac5_analytics_cleanup_failure_is_logged_without_leaking_to_the_client(
    route: RouteHarness, caplog: pytest.LogCaptureFixture
):
    route.clear_analytics_data.side_effect = PermissionError("[Errno 13] Permission denied: '/srv/analytics/gen-1'")

    with caplog.at_level(logging.ERROR, logger=text_router_module.__name__):
        response = route.delete()

    assert response.status_code == 500
    assert response.json() == INTERNAL_ERROR.model_dump()
    assert "/srv" not in response.text and "Permission denied" not in response.text
    errors = _router_errors(caplog)
    assert errors, "a failed analytics cleanup must log an ERROR from the text router"
    assert any("could not clear the analytics data" in r.getMessage().lower() for r in errors), [
        r.getMessage() for r in errors
    ]


def test_ac2_analytics_files_are_cleared_off_the_event_loop_thread(route: RouteHarness):
    # The handler's own coroutine runs on the event loop thread; the blocking file removal must run in a worker thread.
    loop_threads: list[int] = []
    clear_threads: list[int] = []
    original_delete = route.texts.delete_all_documents.side_effect
    original_clear = route.clear_analytics_data.side_effect

    async def _delete_on_loop(*args: Any, **kwargs: Any) -> int:
        loop_threads.append(threading.get_ident())
        return await original_delete(*args, **kwargs)

    def _clear_in_thread(*args: Any, **kwargs: Any) -> None:
        clear_threads.append(threading.get_ident())
        original_clear(*args, **kwargs)

    route.texts.delete_all_documents.side_effect = _delete_on_loop
    route.clear_analytics_data.side_effect = _clear_in_thread

    response = route.delete()

    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": 7}
    assert len(loop_threads) == 1 and len(clear_threads) == 1
    assert clear_threads[0] != loop_threads[0], "clear_analytics_data blocks the event loop"
    # Still under the lock, and still after the rows are deleted.
    assert route.lock_held_during_clear is True
    assert route.events.index("delete-rows") < route.events.index("clear-files") < route.events.index("release")


# ====================================================================================================================
# AC4 / AC5: a failing lock release (the lock expired or was taken over) never replaces the response
# ====================================================================================================================
class LockNotOwnedError(Exception):
    """Stand-in for ``redis.exceptions.LockNotOwnedError`` (redis is not a dependency of the services package)."""


def test_ac4_lock_release_failure_after_a_successful_delete_still_returns_200_and_is_logged(
    route: RouteHarness, caplog: pytest.LogCaptureFixture
):
    route.lock.release.side_effect = LockNotOwnedError("Cannot release a lock that's no longer owned")

    with caplog.at_level(logging.ERROR, logger=text_router_module.__name__):
        response = route.delete()

    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": 7}
    route.texts.delete_all_documents.assert_awaited_once()
    route.clear_analytics_data.assert_called_once()
    route.lock.release.assert_awaited_once()
    assert _router_errors(caplog), "a failed lock release must log an ERROR from the text router"


def test_ac4_lock_release_failure_after_an_active_job_conflict_still_returns_409(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    harness = RouteHarness(monkeypatch, tmp_path, active=1)
    harness.lock.release.side_effect = LockNotOwnedError("Cannot release a lock that's no longer owned")

    with caplog.at_level(logging.ERROR, logger=text_router_module.__name__):
        response = harness.delete()

    body = _assert_error_detail(response, 409)
    assert body["detail"] == "A job is queued or running"
    harness.assert_nothing_deleted()
    harness.lock.release.assert_awaited_once()
    assert _router_errors(caplog), "a failed lock release must log an ERROR from the text router"


# ====================================================================================================================
# AC2 / AC5: TextRepository.delete_all_documents against a fake AsyncSession recording every statement
# ====================================================================================================================
def _sql(stmt: Any) -> str:
    try:
        compiled = stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    except Exception:
        compiled = stmt.compile(dialect=postgresql.dialect())
    return " ".join(str(compiled).split())


class _Result:
    def __init__(self, value: int, rowcount: int) -> None:
        self._value = value
        self.rowcount = rowcount

    def scalar(self) -> int:
        return self._value

    def scalar_one(self) -> int:
        return self._value

    def scalar_one_or_none(self) -> int:
        return self._value

    def all(self) -> list[tuple[int]]:
        return [(self._value,)]

    def fetchall(self) -> list[tuple[int]]:
        return self.all()

    def __iter__(self):
        return iter(self.all())

    def scalars(self) -> Any:
        return MagicMock(all=lambda: [self._value], first=lambda: self._value)


class RecordingSession:
    """Fake ``AsyncSession``: records the statements and the transaction calls in one ordered event list.

    A ``DELETE`` on ``documents`` reports ``documents`` as its rowcount (other tables report 11). Any scalar query
    returns a different number (``documents + 1000``), so a count taken outside the delete is caught. ``fail_on`` makes
    the statement on that table raise ``OperationalError``.
    """

    def __init__(self, documents: int = 4, fail_on: str | None = None, fail_commit: bool = False) -> None:
        self.documents = documents
        self.fail_on = fail_on
        self.fail_commit = fail_commit
        self.statements: list[Any] = []
        self.events: list[str] = []
        self.commit = AsyncMock(side_effect=self._commit)
        self.rollback = AsyncMock(side_effect=self._rollback)
        self.flush = AsyncMock()

    def _record(self, stmt: Any) -> None:
        self.statements.append(stmt)
        table = getattr(getattr(stmt, "table", None), "name", None)
        self.events.append(f"stmt:{table}")
        if self.fail_on is not None and table == self.fail_on:
            raise OperationalError(_sql(stmt), {}, Exception("deadlock detected"))

    async def execute(self, stmt: Any, *_a: Any, **_kw: Any) -> _Result:
        self._record(stmt)
        table = getattr(getattr(stmt, "table", None), "name", None)
        rowcount = self.documents if table == "documents" else 11
        return _Result(self.documents + 1000, rowcount)

    async def scalar(self, stmt: Any, *_a: Any, **_kw: Any) -> int:
        self._record(stmt)
        return self.documents + 1000

    async def scalars(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        self._record(stmt)
        return MagicMock(all=lambda: [self.documents], first=lambda: self.documents)

    async def _commit(self) -> None:
        self.events.append("commit")
        if self.fail_commit:
            raise OperationalError("COMMIT", {}, Exception("could not serialize access"))

    async def _rollback(self) -> None:
        self.events.append("rollback")

    def deletes(self) -> list[Delete]:
        return [s for s in self.statements if isinstance(s, Delete)]


async def _delete_all(session: RecordingSession) -> int:
    return await TextRepository(session).delete_all_documents()  # type: ignore[arg-type, attr-defined]


@pytest.mark.anyio
async def test_ac2_repository_deletes_every_row_of_the_five_tables_and_commits():
    session = RecordingSession(documents=4)

    deleted = await _delete_all(session)

    assert deleted == 4
    deleted_tables = [d.table.name for d in session.deletes()]  # type: ignore[attr-defined]
    assert set(deleted_tables) == DELETED_TABLES
    assert len(deleted_tables) == len(DELETED_TABLES)
    # Only the five deletes run: the count comes from the documents delete's rowcount, not a separate query.
    assert len(session.statements) == len(DELETED_TABLES), [_sql(s) for s in session.statements]
    session.commit.assert_awaited_once()
    session.rollback.assert_not_awaited()
    assert session.events[-1] == "commit"


@pytest.mark.anyio
async def test_ac2_repository_deletes_are_unfiltered():
    session = RecordingSession()

    await _delete_all(session)

    for stmt in session.deletes():
        assert stmt.whereclause is None, _sql(stmt)


@pytest.mark.anyio
async def test_ac2_repository_deletes_topics_explicitly():
    # topics has no FK to documents, so a cascade from documents would leave every topic behind.
    session = RecordingSession()

    await _delete_all(session)

    assert any(d.table.name == "topics" for d in session.deletes())  # type: ignore[attr-defined]


@pytest.mark.anyio
async def test_ac2_repository_deletes_children_before_the_tables_they_reference():
    session = RecordingSession()

    await _delete_all(session)

    order = [d.table.name for d in session.deletes()]  # type: ignore[attr-defined]
    for stmt in session.deletes():
        child = stmt.table.name  # type: ignore[attr-defined]
        for fk in stmt.table.foreign_keys:  # type: ignore[attr-defined]
            parent = fk.column.table.name
            if parent != child and parent in order:
                assert order.index(child) < order.index(parent), f"{child} must be deleted before {parent}: {order}"


@pytest.mark.anyio
async def test_ac2_repository_uses_the_expression_api_and_leaves_other_tables_alone():
    session = RecordingSession()

    await _delete_all(session)

    assert session.statements
    for stmt in session.statements:
        assert isinstance(stmt, ClauseElement), stmt
        assert not isinstance(stmt, TextClause), "raw SQL strings are not allowed"
        assert not isinstance(stmt, str)
    for stmt in session.deletes():
        assert stmt.table.name not in UNTOUCHED_TABLES  # type: ignore[attr-defined]
    for stmt in session.statements:
        sql = _sql(stmt)
        for table in ("jobs", "global_metadata", "annotation_ontology_mappings"):
            assert f" {table}" not in sql, sql
        assert " ontology" not in sql and "ontology." not in sql, sql


@pytest.mark.anyio
@pytest.mark.parametrize("documents", [0, 1, 250])
async def test_ac2_repository_returns_the_number_of_documents(documents: int):
    session = RecordingSession(documents=documents)

    assert await _delete_all(session) == documents


@pytest.mark.anyio
async def test_ac2_repository_returns_the_documents_delete_rowcount_without_a_count_query():
    session = RecordingSession(documents=9)

    deleted = await _delete_all(session)

    assert deleted == 9
    selects = [s for s in session.statements if isinstance(s, Select)]
    assert selects == [], [_sql(s) for s in selects]
    assert [s for s in session.statements if not isinstance(s, Delete)] == []


@pytest.mark.anyio
@pytest.mark.parametrize("fail_on", ["sentence_topics", "texts", "documents"])
async def test_ac5_repository_rolls_back_and_reraises_when_a_delete_fails(fail_on: str):
    session = RecordingSession(fail_on=fail_on)

    with pytest.raises(OperationalError):
        await _delete_all(session)

    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()


@pytest.mark.anyio
async def test_ac5_repository_rolls_back_and_reraises_when_the_commit_fails():
    session = RecordingSession(fail_commit=True)

    with pytest.raises(OperationalError):
        await _delete_all(session)

    session.rollback.assert_awaited_once()
    assert session.events.index("commit") < session.events.index("rollback")


# ====================================================================================================================
# AC4: JobRepository.count_active counts waiting and running jobs of every type
# ====================================================================================================================
class _CountSession:
    def __init__(self, value: int | None) -> None:
        self.value = value
        self.statements: list[str] = []

    async def scalar(self, stmt: Any, *_a: Any, **_kw: Any) -> int | None:
        self.statements.append(_sql(stmt))
        return self.value

    async def execute(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        self.statements.append(_sql(stmt))
        value = self.value
        return MagicMock(scalar=lambda: value, scalar_one=lambda: value or 0, scalar_one_or_none=lambda: value)


@pytest.mark.anyio
async def test_ac4_count_active_counts_waiting_and_running_jobs_of_any_type():
    session = _CountSession(3)

    count = await JobRepository(session).count_active()  # type: ignore[arg-type, attr-defined]

    assert count == 3
    (sql,) = session.statements
    assert "count(" in sql.lower()
    assert "FROM jobs" in sql
    assert "'Waiting'" in sql and "'Running'" in sql
    assert "'Completed'" not in sql and "'Failed'" not in sql and "'Cancelled'" not in sql
    assert "jobs.type" not in sql, "every job type counts"


@pytest.mark.anyio
async def test_ac4_count_active_is_zero_when_no_rows_match():
    session = _CountSession(None)

    count = await JobRepository(session).count_active()  # type: ignore[arg-type, attr-defined]

    assert count == 0


# ====================================================================================================================
# AC2: clear_analytics_data removes every file and generation under the analytics directory
# ====================================================================================================================
def test_ac2_clear_analytics_data_removes_every_entry_and_keeps_the_root(tmp_path: Path):
    root = tmp_path / "analytics"
    _populate_analytics(root)
    assert len(_entries(root)) >= 7

    result = _cleanup().clear_analytics_data(root)

    assert result is None
    assert root.is_dir() and not root.is_symlink()
    assert _entries(root) == []


def test_ac2_clear_analytics_data_does_not_follow_symlinks(tmp_path: Path):
    root = tmp_path / "analytics"
    outside = _make_outside(tmp_path)
    _populate_analytics(root, outside=outside)

    _cleanup().clear_analytics_data(root)

    assert _entries(root) == []
    assert (outside / "keep.txt").read_text() == "keep me"
    assert (outside / "nested" / "also-keep.txt").read_text() == "keep me too"


def test_ac2_clear_analytics_data_on_an_empty_root_keeps_it(tmp_path: Path):
    root = tmp_path / "analytics"
    root.mkdir()

    _cleanup().clear_analytics_data(root)

    assert root.is_dir()
    assert _entries(root) == []


def test_ac2_clear_analytics_data_on_a_missing_root_is_a_no_op(tmp_path: Path):
    root = tmp_path / "analytics"

    _cleanup().clear_analytics_data(root)

    assert not root.exists()
    assert _entries(tmp_path) == []


def test_ac2_clear_analytics_data_leaves_siblings_of_the_root_alone(tmp_path: Path):
    root = tmp_path / "analytics"
    _populate_analytics(root)
    sibling = tmp_path / "models"
    sibling.mkdir()
    (sibling / "weights.bin").write_bytes(b"\x00")

    _cleanup().clear_analytics_data(root)

    assert (sibling / "weights.bin").exists()
    assert _entries(tmp_path) == ["analytics", "models"]


def test_ac2_clear_analytics_data_removes_nested_symlinks_without_following_them(tmp_path: Path):
    root = tmp_path / "analytics"
    outside = _make_outside(tmp_path)
    _populate_analytics(root, outside=outside)
    assert (root / "gen-0002" / "topics").is_symlink()
    assert (root / "gen-0001" / "linked-outside").is_symlink()

    _cleanup().clear_analytics_data(root)

    assert root.is_dir()
    assert _entries(root) == []
    assert sorted(os.listdir(outside)) == ["keep.txt", "nested"]
    assert (outside / "keep.txt").read_text() == "keep me"
    assert os.listdir(outside / "nested") == ["also-keep.txt"]
    assert (outside / "nested" / "also-keep.txt").read_text() == "keep me too"


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores directory permissions")
def test_ac2_clear_analytics_data_removes_current_before_any_other_entry(tmp_path: Path):
    # Every directory under root is made unremovable, so the first directory removal fails. Whatever the iteration
    # order (".topics-*" sorts before "CURRENT"), CURRENT must already be gone: readers never see a CURRENT pointing
    # at a half-deleted generation.
    root = tmp_path / "analytics"
    _populate_analytics(root)
    locked = [p for p in root.iterdir() if p.is_dir() and not p.is_symlink()]
    assert locked
    for path in locked:
        path.chmod(0o500)
    try:
        with pytest.raises(OSError):
            _cleanup().clear_analytics_data(root)
        assert not (root / "CURRENT").exists(), "CURRENT must be removed before any generation directory"
    finally:
        for path in locked:
            path.chmod(0o700)


# ====================================================================================================================
# Story 102-topic-worker-reset-on-delete-all: DELETE /documents also resets the topic model.
#
# Interface under test (agreed design, human-approved):
# - New module ``lang3s.services.domain.topic.reset``: ``delete_reducer_file() -> None`` removes
#   ``config.models_dir / REDUCER_FILE_NAME`` (``topic_reducer.npz``; a missing file is fine), and
#   ``async request_topic_reset(client) -> None`` enqueues on ``config.topic_model_queue_name`` one
#   ``Task(method=TaskMethod.RESET, id=<non-empty unique str>, data=None)`` through ``client.enqueue``.
# - ``delete_all_documents``: after the analytics cleanup succeeds, still holding the lock,
#   ``await asyncio.to_thread(delete_reducer_file)`` (a failure is logged and re-raised: generic 500, no reset is
#   requested), then ``await request_topic_reset(redis)`` with the request's Redis client (a failure is logged with
#   ``logger.exception`` and the response is still 200 ``{"deleted": n}``). Both helpers are imported into the router
#   module. Order: delete rows -> clear analytics -> delete reducer file -> request reset -> release lock.
#
# Story ACs: AC1 (reducer file gone after a successful delete), AC2 (the running worker is told to reset; the worker
# side is in ``test_topic_worker.py``), AC4 (a failed reset request still returns 200 and is logged).
# ====================================================================================================================
RESET_MODULE = "lang3s.services.domain.topic.reset"
REDUCER_FILE = "topic_reducer.npz"


def _reset_module() -> ModuleType:
    return importlib.import_module(RESET_MODULE)


def _reducer_path() -> Path:
    return config.models_dir / REDUCER_FILE


def _write_reducer_file() -> Path:
    path = _reducer_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"PK\x03\x04 fitted reducer")
    return path


def _enqueued(redis: MagicMock) -> list[tuple[str, Any]]:
    """(queue name, item) for every awaited ``redis.enqueue`` call, whether passed by position or by keyword."""
    out: list[tuple[str, Any]] = []
    for c in redis.enqueue.await_args_list:
        args, kwargs = c.args, c.kwargs
        queue = args[0] if args else kwargs["queue_name"]
        item = args[1] if len(args) > 1 else kwargs["item"]
        out.append((queue, item))
    return out


def _task_field(item: Any, name: str) -> Any:
    return item[name] if isinstance(item, dict) else getattr(item, name)


def _assert_one_reset_task(redis: MagicMock) -> Any:
    enqueued = _enqueued(redis)
    assert len(enqueued) == 1, enqueued
    ((queue, item),) = enqueued
    assert queue == config.topic_model_queue_name
    assert _task_field(item, "method") == "reset"
    task_id = _task_field(item, "id")
    assert isinstance(task_id, str) and task_id
    assert _task_field(item, "data") is None
    return item


class ResetHarness(RouteHarness):
    """The story-100 route harness, with ``delete_reducer_file`` and ``request_topic_reset`` in the router module
    replaced by recorders. The recording ``delete_reducer_file`` still removes the real file under ``tmp_path``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, **kwargs: Any) -> None:
        super().__init__(monkeypatch, tmp_path, **kwargs)
        self.lock_held_during_reducer_delete: bool | None = None
        self.lock_held_during_reset_request: bool | None = None
        self.reducer_delete_threads: list[int] = []
        self.reset_clients: list[Any] = []
        self.delete_reducer_file = MagicMock(name="delete_reducer_file", side_effect=self._delete_reducer)
        self.request_topic_reset = AsyncMock(name="request_topic_reset", side_effect=self._request_reset)
        monkeypatch.setattr(text_router_module, "delete_reducer_file", self.delete_reducer_file, raising=False)
        monkeypatch.setattr(text_router_module, "request_topic_reset", self.request_topic_reset, raising=False)

    def _delete_reducer(self, *_a: Any, **_kw: Any) -> None:
        self.events.append("delete-reducer")
        self.lock_held_during_reducer_delete = self.lock.held
        self.reducer_delete_threads.append(threading.get_ident())
        _reset_module().delete_reducer_file()

    async def _request_reset(self, client: Any, *_a: Any, **_kw: Any) -> None:
        self.events.append("request-reset")
        self.lock_held_during_reset_request = self.lock.held
        self.reset_clients.append(client)


@pytest.fixture
def reset_route(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ResetHarness:
    return ResetHarness(monkeypatch, tmp_path)


# --------------------------------------------------------------------------------------------------------------------
# Helpers: delete_reducer_file and request_topic_reset
# --------------------------------------------------------------------------------------------------------------------
def test_102_ac1_delete_reducer_file_removes_topic_reducer_npz_under_models_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.setattr(config, "root_dir", tmp_path)
    path = _write_reducer_file()
    assert path == tmp_path / "models" / "topic_reducer.npz"

    result = _reset_module().delete_reducer_file()

    assert result is None
    assert not path.exists()


def test_102_ac1_delete_reducer_file_uses_the_topic_model_file_name():
    from lang3s.nlp.pipeline.topic.model import REDUCER_FILE_NAME

    assert REDUCER_FILE_NAME == REDUCER_FILE


def test_102_ac1_delete_reducer_file_leaves_other_model_files_alone(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(config, "root_dir", tmp_path)
    _write_reducer_file()
    adapter = config.adapters_dir / "adapter.safetensors"
    adapter.parent.mkdir(parents=True)
    adapter.write_bytes(b"\x00")
    legacy = config.models_dir / "other.npz"
    legacy.write_bytes(b"\x00")

    _reset_module().delete_reducer_file()

    assert adapter.exists() and legacy.exists()
    assert sorted(os.listdir(config.models_dir)) == ["adapters", "other.npz"]


@pytest.mark.parametrize("models_dir_exists", [True, False], ids=["empty-models-dir", "no-models-dir"])
def test_102_ac1_delete_reducer_file_with_no_file_is_a_no_op(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, models_dir_exists: bool
):
    monkeypatch.setattr(config, "root_dir", tmp_path)
    if models_dir_exists:
        config.models_dir.mkdir()

    _reset_module().delete_reducer_file()

    assert not _reducer_path().exists()
    assert config.models_dir.exists() is models_dir_exists


@pytest.mark.anyio
async def test_102_ac2_request_topic_reset_enqueues_one_reset_task_on_the_topic_queue():
    redis = MagicMock(name="redis")
    redis.enqueue = AsyncMock(return_value=1)
    redis.enqueue_many = AsyncMock(return_value=1)
    redis.publish_message = AsyncMock(return_value=1)

    result = await _reset_module().request_topic_reset(redis)

    assert result is None
    item = _assert_one_reset_task(redis)
    from lang3s.services.domain.topic.schemas import Task

    # The worker dequeues it as a Task.
    assert Task.model_validate(item if isinstance(item, dict) else item.model_dump()).method == "reset"
    redis.enqueue_many.assert_not_awaited()
    redis.publish_message.assert_not_awaited()


@pytest.mark.anyio
async def test_102_ac2_each_reset_request_has_its_own_task_id():
    redis = MagicMock(name="redis")
    redis.enqueue = AsyncMock(return_value=1)

    await _reset_module().request_topic_reset(redis)
    await _reset_module().request_topic_reset(redis)

    ids = [_task_field(item, "id") for _, item in _enqueued(redis)]
    assert len(ids) == 2 and ids[0] != ids[1]


@pytest.mark.anyio
async def test_102_ac4_request_topic_reset_lets_an_enqueue_failure_reach_the_caller():
    redis = MagicMock(name="redis")
    redis.enqueue = AsyncMock(side_effect=ConnectionError("redis://secret@cache:6379 refused"))

    with pytest.raises(ConnectionError):
        await _reset_module().request_topic_reset(redis)


# --------------------------------------------------------------------------------------------------------------------
# AC1: after DELETE /documents succeeds, topic_reducer.npz no longer exists
# --------------------------------------------------------------------------------------------------------------------
def test_102_ac1_successful_delete_removes_the_reducer_file(route: RouteHarness):
    path = _write_reducer_file()

    response = route.delete()

    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": 7}
    assert not path.exists()


def test_102_ac1_successful_delete_without_a_reducer_file_still_returns_200(route: RouteHarness):
    assert not _reducer_path().exists()

    response = route.delete()

    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": 7}
    assert not _reducer_path().exists()


def test_102_ac1_router_deletes_the_reducer_file_once_while_holding_the_lock(reset_route: ResetHarness):
    path = _write_reducer_file()

    response = reset_route.delete()

    assert response.status_code == 200, response.text
    reset_route.delete_reducer_file.assert_called_once_with()
    assert reset_route.lock_held_during_reducer_delete is True
    assert not path.exists()


def test_102_ac1_reducer_file_is_deleted_off_the_event_loop_thread(reset_route: ResetHarness):
    loop_threads: list[int] = []
    original_delete = reset_route.texts.delete_all_documents.side_effect

    async def _delete_on_loop(*args: Any, **kwargs: Any) -> int:
        loop_threads.append(threading.get_ident())
        return await original_delete(*args, **kwargs)

    reset_route.texts.delete_all_documents.side_effect = _delete_on_loop

    response = reset_route.delete()

    assert response.status_code == 200, response.text
    assert len(loop_threads) == 1 and len(reset_route.reducer_delete_threads) == 1
    assert reset_route.reducer_delete_threads[0] != loop_threads[0], "delete_reducer_file blocks the event loop"


# --------------------------------------------------------------------------------------------------------------------
# AC2: after DELETE /documents succeeds, the running topic worker is told to reset
# --------------------------------------------------------------------------------------------------------------------
def test_102_ac2_successful_delete_enqueues_one_reset_task_on_the_topic_queue(route: RouteHarness):
    response = route.delete()

    assert response.status_code == 200, response.text
    _assert_one_reset_task(route.redis)
    route.redis.enqueue_many.assert_not_awaited()


def test_102_ac2_router_requests_the_reset_once_with_the_request_redis_client(reset_route: ResetHarness):
    response = reset_route.delete()

    assert response.status_code == 200, response.text
    reset_route.request_topic_reset.assert_awaited_once()
    assert reset_route.reset_clients == [reset_route.redis]


def test_102_ac2_reset_is_requested_after_rows_analytics_and_reducer_are_deleted_and_before_the_lock_is_released(
    reset_route: ResetHarness,
):
    response = reset_route.delete()

    assert response.status_code == 200, response.text
    assert reset_route.events == [
        "acquire",
        "count-active",
        "delete-rows",
        "clear-files",
        "delete-reducer",
        "request-reset",
        "release",
    ]
    assert reset_route.lock_held_during_reset_request is True


@pytest.mark.parametrize("deleted", [0, 3])
def test_102_ac2_reset_is_requested_even_when_no_documents_were_deleted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, deleted: int
):
    # Stale topics and a stale reducer can outlive their documents, so an empty corpus is reset too.
    harness = ResetHarness(monkeypatch, tmp_path, deleted=deleted)

    response = harness.delete()

    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": deleted}
    harness.delete_reducer_file.assert_called_once()
    harness.request_topic_reset.assert_awaited_once()


# --------------------------------------------------------------------------------------------------------------------
# AC4: if the worker cannot be told to reset, DELETE /documents still returns 200 and the failure is logged
# --------------------------------------------------------------------------------------------------------------------
def test_102_ac4_reset_request_failure_still_returns_200_and_is_logged(
    reset_route: ResetHarness, caplog: pytest.LogCaptureFixture
):
    path = _write_reducer_file()
    reset_route.request_topic_reset.side_effect = ConnectionError("redis://secret@cache:6379 refused")

    with caplog.at_level(logging.ERROR, logger=text_router_module.__name__):
        response = reset_route.delete()

    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": 7}
    assert "secret" not in response.text
    reset_route.request_topic_reset.assert_awaited_once()
    errors = _router_errors(caplog)
    assert errors, "a failed reset request must log an ERROR from the text router"
    assert any(r.exc_info for r in errors), "the failure is logged with its traceback (logger.exception)"
    # Everything else still happened, and the lock is released.
    assert not path.exists()
    reset_route.texts.delete_all_documents.assert_awaited_once()
    reset_route.clear_analytics_data.assert_called_once()
    reset_route.lock.release.assert_awaited_once()
    assert not reset_route.lock.held


def test_102_ac4_redis_enqueue_failure_still_returns_200_and_is_logged(
    route: RouteHarness, caplog: pytest.LogCaptureFixture
):
    route.redis.enqueue.side_effect = ConnectionError("redis://secret@cache:6379 refused")

    with caplog.at_level(logging.ERROR, logger=text_router_module.__name__):
        response = route.delete()

    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": 7}
    route.redis.enqueue.assert_awaited_once()
    assert _router_errors(caplog), "a failed reset request must log an ERROR from the text router"
    route.lock.release.assert_awaited_once()


# --------------------------------------------------------------------------------------------------------------------
# Failure paths before the reset: the reducer file is kept and no reset is requested
# --------------------------------------------------------------------------------------------------------------------
def _assert_no_reset(harness: RouteHarness, reducer: Path) -> None:
    assert reducer.exists(), "the reducer file must be kept when the delete does not succeed"
    harness.redis.enqueue.assert_not_awaited()
    harness.redis.enqueue_many.assert_not_awaited()


def test_102_forbidden_request_keeps_the_reducer_and_requests_no_reset(route: RouteHarness):
    reducer = _write_reducer_file()
    analyst = AuthedUser(user_id="u2", role="analyst", permissions=ROLE_CLAIMS["analyst"])

    response = route.delete(user=analyst)

    _assert_error_detail(response, 403)
    _assert_no_reset(route, reducer)


def test_102_lock_held_keeps_the_reducer_and_requests_no_reset(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    harness = RouteHarness(monkeypatch, tmp_path, lock_free=False)
    reducer = _write_reducer_file()

    response = harness.delete()

    _assert_error_detail(response, 409)
    _assert_no_reset(harness, reducer)


def test_102_active_job_keeps_the_reducer_and_requests_no_reset(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    harness = RouteHarness(monkeypatch, tmp_path, active=1)
    reducer = _write_reducer_file()

    response = harness.delete()

    _assert_error_detail(response, 409)
    _assert_no_reset(harness, reducer)


def test_102_row_delete_failure_keeps_the_reducer_and_requests_no_reset(route: RouteHarness):
    reducer = _write_reducer_file()
    route.texts.delete_all_documents.side_effect = OperationalError("DELETE FROM documents", {}, Exception("lost"))

    response = route.delete()

    assert response.status_code == 500
    assert response.json() == INTERNAL_ERROR.model_dump()
    _assert_no_reset(route, reducer)


def test_102_analytics_cleanup_failure_keeps_the_reducer_and_requests_no_reset(route: RouteHarness):
    reducer = _write_reducer_file()
    route.clear_analytics_data.side_effect = PermissionError("[Errno 13] Permission denied: '/srv/analytics'")

    response = route.delete()

    assert response.status_code == 500
    assert response.json() == INTERNAL_ERROR.model_dump()
    _assert_no_reset(route, reducer)


def test_102_reducer_delete_failure_returns_a_generic_500_requests_no_reset_and_releases_the_lock(
    reset_route: ResetHarness, caplog: pytest.LogCaptureFixture
):
    reset_route.delete_reducer_file.side_effect = PermissionError(
        "[Errno 13] Permission denied: '/srv/models/topic_reducer.npz'"
    )

    with caplog.at_level(logging.ERROR, logger=text_router_module.__name__):
        response = reset_route.delete()

    assert response.status_code == 500
    assert response.json() == INTERNAL_ERROR.model_dump()
    assert "/srv" not in response.text and "Permission denied" not in response.text
    reset_route.delete_reducer_file.assert_called_once()
    reset_route.request_topic_reset.assert_not_awaited()
    reset_route.redis.enqueue.assert_not_awaited()
    reset_route.lock.release.assert_awaited_once()
    assert not reset_route.lock.held
    assert _router_errors(caplog), "a failed reducer delete must log an ERROR from the text router"
