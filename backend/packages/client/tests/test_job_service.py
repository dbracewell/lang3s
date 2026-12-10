"""Story 022-api-key-verification: the Python client never leaks the API key and always passes request timeouts.

Story 094-job-list-pagination AC6: ``GET /job`` is paginated, so ``JobService.list_jobs()`` follows ``next_cursor``
across pages and returns every job. The fake ``requests.get`` serves ``/job`` as paginated pages keyed by cursor.
"""

import logging
from typing import Any

import pytest
import requests

from lang3s.client import job as job_module
from lang3s.client.job import JobService
from lang3s.core.schema import File, JobCreateRequest, JobType

API_KEY = "lang3s-api-key-SECRET-abc123"
SECRET_FRAGMENT = "SECRET-abc123"
API_HOST = "http://lang3s.test:23000/"

JOB_JSON = {
    "id": 7,
    "name": "Annotation test",
    "status": "waiting",
    "type_": "annotation",
    "user_id": "user-022",
    "total": 0,
    "completed": 0,
    "failed": 0,
    "created_at": "2026-01-01T00:00:00Z",
}


class FakeResponse:
    def __init__(self, payload: Any, status_code: int = 200, url: str = ""):
        self._payload = payload
        self.status_code = status_code
        self.url = url
        self.headers = {"content-type": "application/json"}
        self.text = repr(payload)

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 400

    def json(self) -> Any:
        return self._payload

    def raise_for_status(self) -> None:
        if not self.ok:
            raise requests.HTTPError(f"{self.status_code}")


def _page(items: list[dict[str, Any]], *, cursor: int, total_pages: int, total: int) -> dict[str, Any]:
    return {
        "items": items,
        "total": total,
        "total_pages": total_pages,
        "next_cursor": cursor + 1 if cursor < total_pages else None,
        "previous_cursor": cursor - 1 if cursor > 1 else None,
    }


class RecordingRequests:
    """Stands in for ``requests.get``/``post``/``delete`` and records every call.

    ``GET /job`` returns the paginated page for the requested ``cursor`` from ``self.pages`` (default: one page).
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.pages: dict[int, dict[str, Any]] = {1: _page([JOB_JSON], cursor=1, total_pages=1, total=1)}

    def _record(self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> FakeResponse:
        self.calls.append((method, args, kwargs))
        url = kwargs.get("url", args[0] if args else "")
        if method == "get" and str(url).rstrip("/").endswith("/job"):
            params = kwargs.get("params") or {}
            cursor = int(params.get("cursor", 1))
            page = self.pages.get(cursor)
            if page is None:
                return FakeResponse({"detail": "no such page"}, status_code=404, url=url)
            return FakeResponse(page, url=url)
        return FakeResponse(dict(JOB_JSON), url=url)

    def list_calls(self) -> list[dict[str, Any]]:
        """Return the kwargs of every ``GET /job`` call, in order."""
        out = []
        for method, args, kwargs in self.calls:
            url = kwargs.get("url", args[0] if args else "")
            if method == "get" and str(url).rstrip("/").endswith("/job"):
                out.append(kwargs)
        return out

    def get(self, *args: Any, **kwargs: Any) -> FakeResponse:
        return self._record("get", args, kwargs)

    def post(self, *args: Any, **kwargs: Any) -> FakeResponse:
        return self._record("post", args, kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> FakeResponse:
        return self._record("delete", args, kwargs)


@pytest.fixture
def fake_requests(monkeypatch: pytest.MonkeyPatch) -> RecordingRequests:
    recorder = RecordingRequests()
    monkeypatch.setattr(job_module.requests, "get", recorder.get)
    monkeypatch.setattr(job_module.requests, "post", recorder.post)
    monkeypatch.setattr(job_module.requests, "delete", recorder.delete)

    def _no_network(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("unexpected real HTTP request in a unit test")

    monkeypatch.setattr(requests.Session, "request", _no_network)
    return recorder


@pytest.fixture
def service() -> JobService:
    return JobService(API_HOST, API_KEY)


def _files() -> list[File]:
    return [
        File(content="First document text.", path="a.txt", doc_id="doc-a"),
        File(content="Second document text.", path="b.txt", doc_id="doc-b"),
    ]


def _assert_key_absent(text: str, where: str) -> None:
    assert API_KEY not in text, f"API key leaked to {where}"
    assert SECRET_FRAGMENT not in text, f"API key fragment leaked to {where}"


# ---------------------------------------------------------------------------------------------------------------------
# AC4: lang3s.client never writes an API key to stdout, stderr or logs
# ---------------------------------------------------------------------------------------------------------------------


def test_ac4_list_jobs_and_annotate_never_output_api_key(
    fake_requests: RecordingRequests,
    service: JobService,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)

    jobs = service.list_jobs()
    job = service.annotate(_files())

    assert [j.id for j in jobs] == [7]
    assert job.id == 7

    captured = capsys.readouterr()
    _assert_key_absent(captured.out, "stdout")
    _assert_key_absent(captured.err, "stderr")
    _assert_key_absent(caplog.text, "logs")
    for record in caplog.records:
        _assert_key_absent(record.getMessage(), "log record")


def test_ac4_list_jobs_does_not_print_api_key(
    fake_requests: RecordingRequests, service: JobService, capsys: pytest.CaptureFixture[str]
) -> None:
    service.list_jobs()
    captured = capsys.readouterr()
    _assert_key_absent(captured.out, "stdout")
    _assert_key_absent(captured.err, "stderr")


def test_ac4_api_key_still_sent_as_bearer_token(fake_requests: RecordingRequests, service: JobService) -> None:
    service.list_jobs()
    service.annotate(_files())

    assert fake_requests.calls, "expected HTTP calls"
    for method, _args, kwargs in fake_requests.calls:
        headers = kwargs.get("headers") or {}
        assert headers.get("Authorization") == f"Bearer {API_KEY}", f"{method} call missing bearer token"


# ---------------------------------------------------------------------------------------------------------------------
# AC5: every requests call in lang3s.client passes a timeout
# ---------------------------------------------------------------------------------------------------------------------


def _assert_all_calls_have_timeout(recorder: RecordingRequests) -> None:
    assert recorder.calls, "expected HTTP calls"
    for method, args, kwargs in recorder.calls:
        url = kwargs.get("url", args[0] if args else None)
        assert "timeout" in kwargs, f"requests.{method}({url!r}) has no timeout"
        timeout = kwargs["timeout"]
        assert timeout is not None, f"requests.{method}({url!r}) has timeout=None"
        values = timeout if isinstance(timeout, tuple) else (timeout,)
        for value in values:
            assert value is not None and value > 0, f"requests.{method}({url!r}) has invalid timeout {timeout!r}"


def test_ac5_list_jobs_passes_timeout(fake_requests: RecordingRequests, service: JobService) -> None:
    service.list_jobs()
    _assert_all_calls_have_timeout(fake_requests)


def test_ac5_create_passes_timeout(fake_requests: RecordingRequests, service: JobService) -> None:
    service.create(JobCreateRequest(type_=JobType.Annotation, name="x"))
    _assert_all_calls_have_timeout(fake_requests)


def test_ac5_get_passes_timeout(fake_requests: RecordingRequests, service: JobService) -> None:
    service.get(7)
    _assert_all_calls_have_timeout(fake_requests)


def test_ac5_delete_passes_timeout(fake_requests: RecordingRequests, service: JobService) -> None:
    service.delete(7)
    _assert_all_calls_have_timeout(fake_requests)


def test_ac5_annotate_passes_timeout_on_every_call(fake_requests: RecordingRequests, service: JobService) -> None:
    service.annotate(_files())
    methods = [method for method, _args, _kwargs in fake_requests.calls]
    # create + one batch + completion + final get
    assert methods.count("post") >= 3
    assert "get" in methods
    _assert_all_calls_have_timeout(fake_requests)


def test_ac5_annotate_with_no_files_passes_timeout(fake_requests: RecordingRequests, service: JobService) -> None:
    service.annotate([])
    _assert_all_calls_have_timeout(fake_requests)


# ---------------------------------------------------------------------------------------------------------------------
# Story 094 AC6: list_jobs follows next_cursor across pages and returns every job
# ---------------------------------------------------------------------------------------------------------------------


def _job_json(job_id: int) -> dict[str, Any]:
    return {**JOB_JSON, "id": job_id, "name": f"Job {job_id}"}


def test_094_ac6_list_jobs_single_page_requests_cursor_1_with_limit_100(
    fake_requests: RecordingRequests, service: JobService
) -> None:
    jobs = service.list_jobs()

    assert [j.id for j in jobs] == [7]
    calls = fake_requests.list_calls()
    assert len(calls) == 1
    assert calls[0]["params"] == {"cursor": 1, "limit": 100}


def test_094_ac6_list_jobs_follows_next_cursor_and_returns_every_job(
    fake_requests: RecordingRequests, service: JobService
) -> None:
    fake_requests.pages = {
        1: _page([_job_json(5), _job_json(4)], cursor=1, total_pages=3, total=5),
        2: _page([_job_json(3), _job_json(2)], cursor=2, total_pages=3, total=5),
        3: _page([_job_json(1)], cursor=3, total_pages=3, total=5),
    }

    jobs = service.list_jobs()

    assert [j.id for j in jobs] == [5, 4, 3, 2, 1]
    calls = fake_requests.list_calls()
    assert [c["params"]["cursor"] for c in calls] == [1, 2, 3]
    assert all(c["params"]["limit"] == 100 for c in calls)
    _assert_all_calls_have_timeout(fake_requests)
    for c in calls:
        assert c["headers"]["Authorization"] == f"Bearer {API_KEY}"


def test_094_ac6_list_jobs_stops_when_next_cursor_is_none(
    fake_requests: RecordingRequests, service: JobService
) -> None:
    # Page 1 says there is no next page, even though page 2 exists: the client must not ask for it.
    fake_requests.pages = {
        1: {**_page([_job_json(2)], cursor=1, total_pages=1, total=1), "next_cursor": None},
        2: _page([_job_json(1)], cursor=2, total_pages=2, total=2),
    }

    jobs = service.list_jobs()

    assert [j.id for j in jobs] == [2]
    assert [c["params"]["cursor"] for c in fake_requests.list_calls()] == [1]


def test_094_ac6_list_jobs_empty_returns_empty_list(fake_requests: RecordingRequests, service: JobService) -> None:
    fake_requests.pages = {1: _page([], cursor=1, total_pages=0, total=0)}

    assert service.list_jobs() == []
    assert [c["params"]["cursor"] for c in fake_requests.list_calls()] == [1]


def test_094_ac6_list_jobs_raises_on_http_error(fake_requests: RecordingRequests, service: JobService) -> None:
    # next_cursor points at a page the server rejects: the error surfaces instead of a partial list.
    fake_requests.pages = {1: _page([_job_json(2)], cursor=1, total_pages=2, total=2)}

    with pytest.raises(requests.HTTPError):
        service.list_jobs()


@pytest.mark.parametrize("next_cursor", [1, 0, -3, "2", 2.0], ids=["same", "zero", "negative", "str", "float"])
def test_094_ac6_list_jobs_stops_on_non_advancing_or_non_int_next_cursor(
    fake_requests: RecordingRequests, service: JobService, next_cursor: Any
) -> None:
    # A next_cursor that does not move forward (or is not an int) must not loop or fetch another page.
    fake_requests.pages = {
        1: {**_page([_job_json(3)], cursor=1, total_pages=2, total=2), "next_cursor": next_cursor},
        2: _page([_job_json(2)], cursor=2, total_pages=2, total=2),
    }

    jobs = service.list_jobs()

    assert [j.id for j in jobs] == [3]
    assert [c["params"]["cursor"] for c in fake_requests.list_calls()] == [1]
