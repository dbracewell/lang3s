"""Story 151-annotate-upload-api: ``POST /job/annotate/upload``.

The route takes ``multipart/form-data`` (``files``, ``file_format``, optional ``parameters`` JSON and optional
``name``), reads every file with ``FileFormat.reader()``, creates one ``annotation`` job and queues the records through
``JobRepository.annotate`` in batches that satisfy ``JobAnnotateRequest``.

The repository and Redis are ``AsyncMock`` stand-ins. ``JOB_UPDATE`` events are observed on the Redis mock's
``publish_message`` (the real ``publish_event`` forwards to the injected client). No database, model or network is
used. Criteria 3 (reader ``doc_id``) lives in ``packages/core/tests/test_file_readers_doc_id.py`` and criterion 9
(regenerated client) in ``frontend/src/lib/features/jobs/codegen.test.ts``.
"""

import datetime
import json
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from lang3s.core.config import Config
from lang3s.core.config import config as core_config
from lang3s.core.schema import (
    MAX_ANNOTATE_FILES_PER_REQUEST,
    MAX_ANNOTATE_TOTAL_CHARS,
    File,
    Job,
    JobAnnotateRequest,
    JobCreateRequest,
    JobStatus,
    JobType,
    JobUpdateRequest,
)
from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler
from lang3s.services.common.deps import get_redis_client
from lang3s.services.common.event import EventType
from lang3s.services.common.exceptions import CodedException, ErrorDetail, TooManyRequestsException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.job.router import get_jobs_repository, jobs_router

UPLOAD_URL = "/job/annotate/upload"
JOB_ID = 42
SECRET = "S3CRET-CONTENT-MARKER-91f2"

CREATOR = AuthedUser(user_id="u-1", role="dataLoader", permissions={"job": ["create"]})
LISTER = AuthedUser(user_id="u-2", role="user", permissions={"job": ["list", "get"]})


def _job(*, total: int = 0, status: JobStatus = JobStatus.Waiting, name: str = "Upload") -> Job:
    now = datetime.datetime(2026, 12, 21, 12, 0, tzinfo=datetime.timezone.utc)
    return Job(
        id=JOB_ID,
        name=name,
        status=status,
        type_=JobType.Annotation,
        user_id=CREATOR.user_id,
        total=total,
        completed=0,
        failed=0,
        created_at=now,
    )


def _repo() -> AsyncMock:
    """A repository mock whose ``annotate`` adds the batch size to the job total, like ``JobRepository.annotate``."""
    repo = AsyncMock()
    repo.get_running_count.return_value = 0
    repo.create.return_value = _job()
    state = {"total": 0}

    async def _annotate(payload: JobAnnotateRequest, redis_client: Any = None) -> Job:
        state["total"] += len(payload.files)
        return _job(total=state["total"], status=JobStatus.Running)

    repo.annotate.side_effect = _annotate
    repo.update.return_value = _job(status=JobStatus.Failed)
    return repo


def _client(user: AuthedUser | None, repo: AsyncMock | None = None) -> tuple[TestClient, AsyncMock, AsyncMock]:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException) -> Any:  # pyright: ignore[reportUnusedFunction]
        return await global_coded_exception_handler(request, exc)

    app.include_router(jobs_router)
    if user is not None:
        app.dependency_overrides[require_auth] = lambda: user
    repo = repo if repo is not None else _repo()
    redis = AsyncMock()
    app.dependency_overrides[get_jobs_repository] = lambda: repo
    app.dependency_overrides[get_redis_client] = lambda: redis
    return TestClient(app, raise_server_exceptions=False), repo, redis


def _post(
    client: TestClient,
    files: list[tuple[str, bytes]],
    file_format: str,
    *,
    parameters: str | None = None,
    name: str | None = None,
):
    data: dict[str, str] = {"file_format": file_format}
    if parameters is not None:
        data["parameters"] = parameters
    if name is not None:
        data["name"] = name
    multipart = [("files", (filename, content, "application/octet-stream")) for filename, content in files]
    return client.post(UPLOAD_URL, data=data, files=multipart or None)


def _csv(rows: list[str], header: str = "content") -> bytes:
    return ("\n".join([header, *rows]) + "\n").encode("utf-8")


def _annotate_requests(repo: AsyncMock) -> list[JobAnnotateRequest]:
    requests: list[JobAnnotateRequest] = []
    for call in repo.annotate.await_args_list:
        payload = call.args[0] if call.args else call.kwargs["payload"]
        assert isinstance(payload, JobAnnotateRequest)
        requests.append(payload)
    return requests


def _queued(repo: AsyncMock) -> list[File]:
    return [f for request in _annotate_requests(repo) for f in request.files]


def _job_update_events(redis: AsyncMock) -> list[dict[str, Any]]:
    events = []
    for call in redis.publish_message.await_args_list:
        message = call.args[1] if len(call.args) > 1 else call.kwargs["message"]
        if message["type"] == EventType.JOB_UPDATE.value:
            events.append(message)
    return events


def _assert_nothing_created(repo: AsyncMock, redis: AsyncMock) -> None:
    repo.create.assert_not_awaited()
    repo.annotate.assert_not_awaited()
    assert _job_update_events(redis) == []


def _assert_error(response: Any, code: int) -> dict[str, Any]:
    assert response.status_code == code, response.text
    body = response.json()
    ErrorDetail.model_validate(body)
    assert body["code"] == code
    assert SECRET not in response.text
    return body


@pytest.fixture
def tmp_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the process temp directory at an empty folder so leftover upload files are visible."""
    root = tmp_path / "server-tmp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


# --------------------------------------------------------------------------------------------------------------------
# Criterion 1: route, multipart contract, job creation, batching and completion
# --------------------------------------------------------------------------------------------------------------------


def test_openapi_registers_multipart_upload_operation_returning_201():
    operation = main_app.openapi()["paths"][UPLOAD_URL]["post"]
    assert operation["operationId"] == "jobsAnnotateUpload"
    assert "multipart/form-data" in operation["requestBody"]["content"]
    assert "201" in operation["responses"]


def test_csv_upload_creates_one_annotation_job_and_returns_201_with_record_total(tmp_root: Path):
    client, repo, _ = _client(CREATOR)

    response = _post(client, [("rows.csv", _csv(["first doc", "second doc", "third doc"]))], "csv")

    assert response.status_code == 201, response.text
    job = Job.model_validate(response.json())
    assert job.id == JOB_ID
    assert job.total == 3
    repo.create.assert_awaited_once()
    create_request, owner = repo.create.await_args.args
    assert isinstance(create_request, JobCreateRequest)
    assert create_request.type_ == JobType.Annotation
    assert owner == CREATOR.user_id
    assert [f.content for f in _queued(repo)] == ["first doc", "second doc", "third doc"]


def test_records_from_every_uploaded_file_are_queued_on_the_created_job(tmp_root: Path):
    client, repo, redis = _client(CREATOR)

    response = _post(
        client,
        [("a.jsonl", b'{"content": "one"}\n{"content": "two"}\n'), ("b.jsonl", b'{"content": "three"}\n')],
        "json_lines",
    )

    assert response.status_code == 201, response.text
    assert response.json()["total"] == 3
    assert sorted(f.content for f in _queued(repo)) == ["one", "three", "two"]
    for call in repo.annotate.await_args_list:
        assert call.kwargs.get("redis_client") is redis
    assert all(request.id == JOB_ID for request in _annotate_requests(repo))


def test_job_is_created_after_the_running_check_and_before_any_record_is_queued(tmp_root: Path):
    client, repo, _ = _client(CREATOR)

    response = _post(client, [("rows.csv", _csv(["a", "b"]))], "csv")

    assert response.status_code == 201, response.text
    names = [call[0] for call in repo.mock_calls if call[0] in ("get_running_count", "create", "annotate")]
    assert names[0] == "get_running_count"
    assert names[1] == "create"
    assert set(names[2:]) == {"annotate"}
    repo.get_running_count.assert_awaited_with(JobType.Annotation)


def test_job_is_marked_complete_by_a_final_complete_request(tmp_root: Path):
    client, repo, _ = _client(CREATOR)

    response = _post(client, [("rows.csv", _csv(["a", "b"]))], "csv")

    assert response.status_code == 201, response.text
    requests = _annotate_requests(repo)
    assert [r.complete for r in requests].count(True) == 1
    assert requests[-1].complete is True


def test_more_records_than_one_request_allows_are_split_into_valid_batches(tmp_root: Path):
    count = MAX_ANNOTATE_FILES_PER_REQUEST * 2 + 1
    client, repo, _ = _client(CREATOR)

    response = _post(client, [("rows.csv", _csv([f"doc {i}" for i in range(count)]))], "csv")

    assert response.status_code == 201, response.text
    assert response.json()["total"] == count
    requests = _annotate_requests(repo)
    assert len(requests) >= 3
    assert all(len(r.files) <= MAX_ANNOTATE_FILES_PER_REQUEST for r in requests)
    assert [f.content for f in _queued(repo)] == [f"doc {i}" for i in range(count)]


def test_records_whose_total_text_exceeds_the_char_limit_are_split_across_requests(tmp_root: Path):
    per_file = MAX_ANNOTATE_TOTAL_CHARS // 2 - 10
    client, repo, _ = _client(CREATOR)

    response = _post(client, [(f"{n}.txt", n.encode() * per_file) for n in ("a", "b", "c")], "text")

    assert response.status_code == 201, response.text
    assert response.json()["total"] == 3
    requests = _annotate_requests(repo)
    assert all(sum(len(f.content) for f in r.files) <= MAX_ANNOTATE_TOTAL_CHARS for r in requests)
    assert sorted(f.path for f in _queued(repo)) == ["a.txt", "b.txt", "c.txt"]


def test_custom_name_is_used_for_the_job(tmp_root: Path):
    client, repo, _ = _client(CREATOR)

    response = _post(client, [("notes.txt", b"hello")], "text", name="My upload")

    assert response.status_code == 201, response.text
    assert repo.create.await_args.args[0].name == "My upload"


def test_default_name_is_annotation_followed_by_an_iso_timestamp(tmp_root: Path):
    client, repo, _ = _client(CREATOR)

    response = _post(client, [("notes.txt", b"hello")], "text")

    assert response.status_code == 201, response.text
    name = repo.create.await_args.args[0].name
    assert name.startswith("Annotation ")
    datetime.datetime.fromisoformat(name.removeprefix("Annotation "))


def test_name_longer_than_255_characters_is_rejected_without_a_job(tmp_root: Path):
    client, repo, redis = _client(CREATOR)

    response = _post(client, [("notes.txt", b"hello")], "text", name="x" * 256)

    assert response.status_code in (400, 422), response.text
    _assert_nothing_created(repo, redis)


def test_parameters_are_passed_to_the_reader(tmp_root: Path):
    client, repo, _ = _client(CREATOR)
    body = _csv(["t1,body one", "t2,body two"], header="title,text")

    response = _post(client, [("rows.csv", body)], "csv", parameters=json.dumps({"content": "text", "title": "title"}))

    assert response.status_code == 201, response.text
    queued = _queued(repo)
    assert [f.content for f in queued] == ["body one", "body two"]
    assert [f.metadata.get("title") for f in queued] == ["t1", "t2"]


# --------------------------------------------------------------------------------------------------------------------
# Criterion 2: base-name paths and doc ids, no server temp path, temp cleanup
# --------------------------------------------------------------------------------------------------------------------


def test_multi_record_paths_and_doc_ids_use_the_base_name_and_index(tmp_root: Path):
    client, repo, _ = _client(CREATOR)

    response = _post(client, [("C:\\data\\rows.csv", _csv(["a", "b"]))], "csv")

    assert response.status_code == 201, response.text
    queued = _queued(repo)
    assert [f.path for f in queued] == ["rows.csv-0", "rows.csv-1"]
    assert [f.doc_id for f in queued] == ["rows.csv-0", "rows.csv-1"]


def test_forward_slash_client_directories_are_removed(tmp_root: Path):
    client, repo, _ = _client(CREATOR)

    response = _post(
        client, [("../../exports/2026/items.jsonl", b'{"content": "x"}\n{"content": "y"}\n')], "json_lines"
    )

    assert response.status_code == 201, response.text
    queued = _queued(repo)
    assert [f.path for f in queued] == ["items.jsonl-0", "items.jsonl-1"]
    assert [f.doc_id for f in queued] == ["items.jsonl-0", "items.jsonl-1"]


def test_single_record_file_uses_the_bare_base_name(tmp_root: Path):
    client, repo, _ = _client(CREATOR)

    response = _post(client, [("docs/notes.txt", b"plain text")], "text")

    assert response.status_code == 201, response.text
    queued = _queued(repo)
    assert [(f.path, f.doc_id, f.content) for f in queued] == [("notes.txt", "notes.txt", "plain text")]


def test_doc_id_parameter_takes_ids_from_the_column_but_path_stays_base_name_based(tmp_root: Path):
    client, repo, _ = _client(CREATOR)
    body = _csv(["id-1,alpha", ",beta"], header="id,content")

    response = _post(client, [("rows.csv", body)], "csv", parameters=json.dumps({"doc_id": "id"}))

    assert response.status_code == 201, response.text
    queued = _queued(repo)
    assert [f.doc_id for f in queued] == ["id-1", "rows.csv-1"]
    assert [f.path for f in queued] == ["rows.csv-0", "rows.csv-1"]


def test_no_queued_record_mentions_the_server_temp_directory(tmp_root: Path):
    client, repo, _ = _client(CREATOR)

    response = _post(
        client,
        [("rows.csv", _csv(["a", "b"])), ("more.csv", _csv(["c"]))],
        "csv",
        parameters=json.dumps({"title": "missing_title_column"}),
    )

    assert response.status_code == 201, response.text
    queued = _queued(repo)
    assert len(queued) == 3
    for f in queued:
        serialized = f.model_dump_json()
        assert str(tmp_root) not in serialized
        assert tempfile.gettempdir() not in serialized


def test_temp_files_are_removed_after_a_successful_upload(tmp_root: Path):
    client, _, _ = _client(CREATOR)

    response = _post(client, [("rows.csv", _csv(["a", "b"])), ("notes.csv", _csv(["c"]))], "csv")

    assert response.status_code == 201, response.text
    assert list(tmp_root.iterdir()) == []


def test_temp_files_are_removed_after_a_rejected_upload(tmp_root: Path):
    client, _, _ = _client(CREATOR)

    response = _post(client, [("good.json", b'[{"content": "ok"}]'), ("bad.json", b"{not json")], "json")

    _assert_error(response, 400)
    assert list(tmp_root.iterdir()) == []


# --------------------------------------------------------------------------------------------------------------------
# Criterion 4: 400 on bad parameters, no files, duplicate names, or reader rejections; no job, nothing queued
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("parameters", ["{not json", "[1, 2]", json.dumps({"metadata": "not-a-list"})])
def test_invalid_parameters_return_400_without_a_job(tmp_root: Path, parameters: str):
    client, repo, redis = _client(CREATOR)

    response = _post(client, [("rows.csv", _csv(["a"]))], "csv", parameters=parameters)

    _assert_error(response, 400)
    _assert_nothing_created(repo, redis)


def test_no_files_returns_400_without_a_job(tmp_root: Path):
    client, repo, redis = _client(CREATOR)

    response = _post(client, [], "csv")

    _assert_error(response, 400)
    _assert_nothing_created(repo, redis)


def test_duplicate_base_names_return_400_naming_the_file(tmp_root: Path):
    client, repo, redis = _client(CREATOR)

    response = _post(client, [("a/rows.csv", _csv(["one"])), ("b/rows.csv", _csv([SECRET]))], "csv")

    body = _assert_error(response, 400)
    assert "rows.csv" in body["detail"]
    _assert_nothing_created(repo, redis)


@pytest.mark.parametrize("filename", ["..", ".", "dir/", "a\\.."])
def test_empty_or_dot_base_names_return_400(tmp_root: Path, filename: str):
    client, repo, redis = _client(CREATOR)

    response = _post(client, [(filename, f"content\n{SECRET}\n".encode())], "csv")

    _assert_error(response, 400)
    _assert_nothing_created(repo, redis)


@pytest.mark.parametrize(
    ("file_format", "filename"),
    [("text", "notes.csv"), ("csv", "rows.txt"), ("json", "data.csv"), ("markdown", "readme.txt"), ("csv", "rows")],
)
def test_extension_outside_the_format_catalog_returns_400_naming_the_file(
    tmp_root: Path, file_format: str, filename: str
):
    client, repo, redis = _client(CREATOR)

    response = _post(
        client, [("ok" + _ok_suffix(file_format), _ok_body(file_format)), (filename, SECRET.encode())], file_format
    )

    body = _assert_error(response, 400)
    assert filename in body["detail"]
    _assert_nothing_created(repo, redis)


def _ok_suffix(file_format: str) -> str:
    return {"text": ".txt", "csv": ".csv", "json": ".json", "markdown": ".md"}[file_format]


def _ok_body(file_format: str) -> bytes:
    return {
        "text": b"fine",
        "csv": b"content\nfine\n",
        "json": b'[{"content": "fine"}]',
        "markdown": b"# fine",
    }[file_format]


@pytest.mark.parametrize(
    ("file_format", "filename", "content"),
    [
        ("csv", "bad.csv", f"content\n{SECRET}{'a' * 200_000}\n".encode()),
        ("json", "bad.json", f'{{"content": "{SECRET}", '.encode()),
        ("json", "bad.json", f'["{SECRET}"]'.encode()),
        ("json", "bad.json", f'"{SECRET}"'.encode()),
        ("json_lines", "bad.jsonl", f'{{"content": "ok"}}\n{{"content": "{SECRET}"\n'.encode()),
        ("file", "bad.json", json.dumps({"title": SECRET}).encode()),
        ("file_lines", "bad.jsonl", (json.dumps({"content": "ok"}) + "\n" + json.dumps({"path": SECRET})).encode()),
    ],
    ids=[
        "csv-field-too-large",
        "json-truncated",
        "json-array-of-strings",
        "json-scalar",
        "jsonl-truncated",
        "file-not-a-File",
        "file-lines-not-a-File",
    ],
)
def test_malformed_file_returns_400_naming_the_file_without_its_content(
    tmp_root: Path, file_format: str, filename: str, content: bytes
):
    client, repo, redis = _client(CREATOR)

    response = _post(client, [(filename, content)], file_format)

    body = _assert_error(response, 400)
    assert filename in body["detail"]
    _assert_nothing_created(repo, redis)


@pytest.mark.parametrize(("file_format", "filename"), [("text", "latin.txt"), ("csv", "latin.csv")])
def test_undecodable_bytes_return_400_naming_the_file(tmp_root: Path, file_format: str, filename: str):
    client, repo, redis = _client(CREATOR)
    content = b"content\n" + SECRET.encode() + b"\xff\xfe\xfa caf\xe9\n"

    response = _post(client, [(filename, content)], file_format, parameters=json.dumps({"encoding": "utf-8"}))

    body = _assert_error(response, 400)
    assert filename in body["detail"]
    _assert_nothing_created(repo, redis)


def test_a_single_record_larger_than_the_char_limit_returns_400(tmp_root: Path):
    client, repo, redis = _client(CREATOR)

    response = _post(client, [("huge.txt", b"z" * (MAX_ANNOTATE_TOTAL_CHARS + 1))], "text")

    body = _assert_error(response, 400)
    assert "huge.txt" in body["detail"]
    _assert_nothing_created(repo, redis)


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5: 413 when the total upload size exceeds annotate_upload_max_bytes
# --------------------------------------------------------------------------------------------------------------------


def test_config_default_upload_limit_is_100_mib():
    assert Config.model_fields["annotate_upload_max_bytes"].default == 100 * 1024 * 1024


def test_payload_too_large_exception_is_a_coded_413():
    from lang3s.services.common.exceptions import PayloadTooLargeException  # new in this story

    exc = PayloadTooLargeException()
    assert isinstance(exc, CodedException)
    assert exc.code == 413


def test_total_size_over_the_limit_returns_413_without_a_job(tmp_root: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(core_config, "annotate_upload_max_bytes", 50, raising=False)
    client, repo, redis = _client(CREATOR)

    # Each file is under the limit on its own; together they are 60 bytes.
    response = _post(client, [("a.txt", b"a" * 30), ("b.txt", SECRET.encode() + b"b" * (30 - len(SECRET)))], "text")

    _assert_error(response, 413)
    _assert_nothing_created(repo, redis)
    assert list(tmp_root.iterdir()) == []


def test_total_size_exactly_at_the_limit_is_accepted(tmp_root: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(core_config, "annotate_upload_max_bytes", 50, raising=False)
    client, repo, _ = _client(CREATOR)

    response = _post(client, [("a.txt", b"a" * 25), ("b.txt", b"b" * 25)], "text")

    assert response.status_code == 201, response.text
    assert response.json()["total"] == 2


# --------------------------------------------------------------------------------------------------------------------
# Criterion 6: 429 before creating a job when an annotation job is running
# --------------------------------------------------------------------------------------------------------------------


def test_running_annotation_job_returns_429_before_a_job_is_created(tmp_root: Path):
    repo = _repo()
    repo.get_running_count.return_value = 1
    client, repo, redis = _client(CREATOR, repo)

    response = _post(client, [("rows.csv", _csv(["a"]))], "csv")

    _assert_error(response, 429)
    repo.get_running_count.assert_awaited_with(JobType.Annotation)
    _assert_nothing_created(repo, redis)
    repo.update.assert_not_awaited()


def test_429_race_during_queueing_marks_the_new_job_failed(tmp_root: Path):
    repo = _repo()
    repo.annotate.side_effect = TooManyRequestsException()
    client, repo, _ = _client(CREATOR, repo)

    response = _post(client, [("rows.csv", _csv(["a"]))], "csv")

    _assert_error(response, 429)
    repo.create.assert_awaited_once()
    repo.update.assert_awaited_once()
    update = repo.update.await_args.args[0]
    assert isinstance(update, JobUpdateRequest)
    assert update.id == JOB_ID
    assert update.status == JobStatus.Failed
    assert list(tmp_root.iterdir()) == []


def test_unexpected_queueing_error_marks_the_new_job_failed(tmp_root: Path):
    repo = _repo()
    repo.annotate.side_effect = ConnectionError("redis down")
    client, repo, _ = _client(CREATOR, repo)

    response = _post(client, [("rows.csv", _csv(["a"]))], "csv")

    assert response.status_code == 500
    assert "redis down" not in response.text
    update = repo.update.await_args.args[0]
    assert update.id == JOB_ID
    assert update.status == JobStatus.Failed


# --------------------------------------------------------------------------------------------------------------------
# Criterion 7: authorization and authentication
# --------------------------------------------------------------------------------------------------------------------


def test_user_without_job_create_gets_403_and_no_job(tmp_root: Path):
    client, repo, redis = _client(LISTER)

    response = _post(client, [("rows.csv", _csv(["a"]))], "csv")

    _assert_error(response, 403)
    assert repo.mock_calls == []
    assert redis.mock_calls == []


def test_request_without_a_token_gets_401(tmp_root: Path):
    client, repo, _ = _client(None)

    response = _post(client, [("rows.csv", _csv(["a"]))], "csv")

    assert response.status_code == 401
    assert repo.mock_calls == []


# --------------------------------------------------------------------------------------------------------------------
# Criterion 8: JOB_UPDATE is published
# --------------------------------------------------------------------------------------------------------------------


def test_job_update_events_are_published_for_the_caller(tmp_root: Path):
    client, _, redis = _client(CREATOR)

    response = _post(client, [("rows.csv", _csv(["a", "b"]))], "csv")

    assert response.status_code == 201, response.text
    events = _job_update_events(redis)
    assert len(events) >= 1
    assert all(event["userId"] == CREATOR.user_id for event in events)
    assert all(event["payload"]["id"] == JOB_ID for event in events)
    assert events[-1]["payload"] == response.json()


# --------------------------------------------------------------------------------------------------------------------
# Review follow-ups (human-approved edge cases)
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [json.dumps([SECRET]), json.dumps(SECRET), "123", "null"],
    ids=["array", "string", "number", "null"],
)
def test_json_lines_line_that_is_not_an_object_returns_400_naming_the_file(tmp_root: Path, line: str):
    """Criterion 4 (M1): a JSON Lines line that is valid JSON but not an object is a reader rejection, not a 500."""
    client, repo, redis = _client(CREATOR)

    response = _post(client, [("rows.jsonl", ('{"content": "ok"}\n' + line + "\n").encode())], "json_lines")

    body = _assert_error(response, 400)
    assert "rows.jsonl" in body["detail"]
    _assert_nothing_created(repo, redis)


def test_long_csv_base_name_keeps_name_index_doc_ids(tmp_root: Path):
    """Criterion 2 (M2a): ids are built from the base name, so the server temp path must not count against 255."""
    name = "a" * 196 + ".csv"
    client, repo, _ = _client(CREATOR)

    response = _post(client, [(name, _csv(["one", "two"]))], "csv")

    assert response.status_code == 201, response.text
    queued = _queued(repo)
    assert [f.path for f in queued] == [f"{name}-0", f"{name}-1"]
    assert [f.doc_id for f in queued] == [f"{name}-0", f"{name}-1"]


def test_long_text_base_name_is_the_path_doc_id_and_its_stem_the_title(tmp_root: Path):
    """Criterion 2 (M2b): a 200-character single-record name is accepted and its title is the real stem."""
    stem = "t" * 196
    name = stem + ".txt"
    client, repo, _ = _client(CREATOR)

    response = _post(client, [(name, b"hello")], "text")

    assert response.status_code == 201, response.text
    queued = _queued(repo)
    assert [(f.path, f.doc_id) for f in queued] == [(name, name)]
    assert queued[0].metadata["title"] == stem


@pytest.mark.parametrize(
    ("file_format", "filename", "stem"),
    [("text", "notes.txt", "notes"), ("markdown", "readme.md", "readme"), ("html", "page.html", "page")],
)
def test_single_file_title_is_the_uploaded_file_stem(tmp_root: Path, file_format: str, filename: str, stem: str):
    """Criterion 2 (M2b): the title comes from the uploaded base name, not a temporary file name."""
    client, repo, _ = _client(CREATOR)

    response = _post(client, [(f"client/dir/{filename}", b"hello")], file_format)

    assert response.status_code == 201, response.text
    queued = _queued(repo)
    assert len(queued) == 1
    assert queued[0].metadata["title"] == stem


@pytest.mark.parametrize(
    ("file_format", "filename"),
    [("csv", "b" * 300 + ".csv"), ("text", "c" * 256 + ".txt")],
    ids=["csv-300", "text-260"],
)
def test_name_whose_doc_id_cannot_fit_returns_400_not_500(tmp_root: Path, file_format: str, filename: str):
    """Criterion 4 (M2c): a base name too long for a 255-character doc id is rejected cleanly."""
    client, repo, redis = _client(CREATOR)
    content = _csv(["one"]) if file_format == "csv" else b"hello"

    response = _post(client, [(filename, content)], file_format)

    _assert_error(response, 400)
    _assert_nothing_created(repo, redis)
    assert list(tmp_root.iterdir()) == []


@pytest.mark.parametrize(
    ("file_format", "filename", "content"),
    [("csv", "rows.csv", b"content\n"), ("json", "rows.json", b"[]"), ("json_lines", "rows.jsonl", b"")],
    ids=["csv-header-only", "json-empty-array", "jsonl-empty"],
)
def test_upload_with_no_records_returns_400_without_a_job(
    tmp_root: Path, file_format: str, filename: str, content: bytes
):
    """Criterion 1/4 (T2): zero records read means no job is created."""
    client, repo, redis = _client(CREATOR)

    response = _post(client, [(filename, content)], file_format)

    _assert_error(response, 400)
    _assert_nothing_created(repo, redis)


def test_file_format_records_keep_their_own_path_and_doc_id(tmp_root: Path):
    """Criterion 2 (T3): serialized File records carry their own path and doc_id, which are kept."""
    client, repo, _ = _client(CREATOR)
    record = {"content": "body", "path": "orig/a.txt", "doc_id": "doc-123"}

    response = _post(client, [("saved.json", json.dumps(record).encode())], "file")

    assert response.status_code == 201, response.text
    assert [(f.path, f.doc_id, f.content) for f in _queued(repo)] == [("orig/a.txt", "doc-123", "body")]


def test_file_lines_records_keep_their_own_path_and_doc_id(tmp_root: Path):
    """Criterion 2 (T3): every serialized File line keeps its own path and doc_id."""
    client, repo, _ = _client(CREATOR)
    lines = [
        {"content": "one", "path": "orig/one.txt", "doc_id": "id-1"},
        {"content": "two", "path": "orig/two.txt", "doc_id": "id-2"},
    ]
    body = ("\n".join(json.dumps(line) for line in lines) + "\n").encode()

    response = _post(client, [("saved.jsonl", body)], "file_lines")

    assert response.status_code == 201, response.text
    assert [(f.path, f.doc_id) for f in _queued(repo)] == [("orig/one.txt", "id-1"), ("orig/two.txt", "id-2")]


def _assert_failed_job_update_published(redis: AsyncMock) -> None:
    events = _job_update_events(redis)
    failed = [e for e in events if e["payload"]["status"] == JobStatus.Failed.value]
    assert failed, events
    assert failed[-1]["payload"]["id"] == JOB_ID
    assert failed[-1]["userId"] == CREATOR.user_id


def test_429_race_during_queueing_publishes_a_failed_job_update(tmp_root: Path):
    """Criterion 6/8 (T4): the job marked failed after a race is announced with a JOB_UPDATE event."""
    repo = _repo()
    repo.annotate.side_effect = TooManyRequestsException()
    client, repo, redis = _client(CREATOR, repo)

    response = _post(client, [("rows.csv", _csv(["a"]))], "csv")

    _assert_error(response, 429)
    _assert_failed_job_update_published(redis)


def test_unexpected_queueing_error_publishes_a_failed_job_update(tmp_root: Path):
    """Criterion 8 (T4): an unexpected queueing error also announces the failed job."""
    repo = _repo()
    repo.annotate.side_effect = ConnectionError("redis down")
    client, repo, redis = _client(CREATOR, repo)

    response = _post(client, [("rows.csv", _csv(["a"]))], "csv")

    assert response.status_code == 500
    _assert_failed_job_update_published(redis)


def test_unknown_encoding_parameter_returns_400_without_a_job(tmp_root: Path):
    """Criterion 4 (T6a): an encoding Python does not know is a bad-parameters error, not a 500."""
    client, repo, redis = _client(CREATOR)

    response = _post(
        client, [("rows.csv", _csv(["a"]))], "csv", parameters=json.dumps({"encoding": "no-such-encoding"})
    )

    _assert_error(response, 400)
    _assert_nothing_created(repo, redis)
