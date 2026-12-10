"""Story 094-job-list-pagination: ``GET /job`` returns one sorted, filtered page of jobs with UTC timestamps.

Acceptance criteria covered here:
  AC1: ``GET /job`` takes ``cursor``/``limit`` and returns ``JobListResponse(PaginatedResponse[Job])`` with paging
       fields computed like ``GET /analytics/entity_counts``. Non-admins are scoped to their own jobs.
  AC2: ``order_by``/``order`` sort in SQL with missing values last and ties broken by newest id.
  AC3: ``name`` (case-insensitive substring, ``%``/``_`` literal) and ``status`` filter both ``total`` and ``items``.
  AC4: invalid query parameters return 422 without calling the repository.
  AC5: Job timestamps serialise as UTC with a ``Z`` suffix in API responses and ``job:update`` events, and the
       OpenAPI schema marks ``started_at``/``completed_at`` as ``anyOf`` date-time/null.

The repository gets an ``AsyncMock`` session (``scalar`` -> total, ``scalars`` -> rows) and its SQL is compiled for
Postgres with literal binds, the same way ``test_job.py::test_repository_list_jobs_and_delete`` does. Router tests
override the repository, Redis and ``require_auth``, so nothing touches a database, Redis or JWKS.
"""

import datetime
import re
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from lang3s.core.schema import Job, JobStatus, JobType
from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler
from lang3s.services.common.deps import get_redis_client
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.schemas import PaginatedQuery, PaginatedResponse
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.job.models import JobModel
from lang3s.services.domain.job.repository import JobRepository
from lang3s.services.domain.job.router import get_jobs_repository, jobs_router
from lang3s.services.domain.job.schemas import JobListQuery, JobListResponse

UTC = datetime.timezone.utc
OWNER = AuthedUser(user_id="owner-1", role="dataLoader", permissions={"job": ["list", "get", "delete", "create"]})
ADMIN = AuthedUser(user_id="admin-1", role="admin", permissions={"job": ["list", "get", "delete", "create"]})


def _compile(stmt: Any) -> str:
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def _job_model(job_id: int = 1, user_id: str = "u-1", status: JobStatus = JobStatus.Waiting) -> JobModel:
    now = datetime.datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    return JobModel(
        id=job_id,
        name=f"Job {job_id}",
        status=status,
        type_=JobType.Annotation,
        user_id=user_id,
        total=0,
        completed=0,
        failed=0,
        metadata_json={},
        created_at=now,
        updated_at=now,
        started_at=None,
        completed_at=None,
    )


def _job(job_id: int = 9, user_id: str = "owner-1", **times: datetime.datetime | None) -> Job:
    return Job(
        id=job_id,
        name=f"Job {job_id}",
        status=JobStatus.Running,
        type_=JobType.Annotation,
        user_id=user_id,
        total=0,
        completed=0,
        failed=0,
        created_at=times.get("created_at", datetime.datetime(2026, 12, 8, 12, 0, tzinfo=UTC)),
        started_at=times.get("started_at"),
        completed_at=times.get("completed_at"),
    )


def _session(total: int | None, rows: list[JobModel] | None = None) -> AsyncMock:
    session = AsyncMock()
    session.scalar.return_value = total
    scalars_result = MagicMock()
    scalars_result.all.return_value = rows or []
    scalars_result.__iter__.side_effect = lambda: iter(rows or [])
    session.scalars.return_value = scalars_result
    return session


async def _list(session: AsyncMock, user_id: str | None = None, **query: Any) -> Any:
    repo = JobRepository(session)
    return await repo.list_jobs(JobListQuery(**query), user_id=user_id)


def _count_sql(session: AsyncMock) -> str:
    session.scalar.assert_awaited()
    return _compile(session.scalar.await_args.args[0])


def _page_sql(session: AsyncMock) -> str:
    session.scalars.assert_awaited()
    return _compile(session.scalars.await_args.args[0])


def _order_clause(page_sql: str) -> str:
    match = re.search(r"ORDER BY (.*?)(?:\s+LIMIT\b|$)", page_sql, flags=re.DOTALL)
    assert match is not None, f"page query has no ORDER BY: {page_sql}"
    return match.group(1).strip()


def _build_client(user: AuthedUser, repo: AsyncMock, redis: AsyncMock | None = None) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def coded_handler(request: Any, exc: CodedException) -> Any:
        return await global_coded_exception_handler(request, exc)

    app.include_router(jobs_router)
    app.dependency_overrides[require_auth] = lambda: user
    app.dependency_overrides[get_jobs_repository] = lambda: repo
    app.dependency_overrides[get_redis_client] = lambda: redis if redis is not None else AsyncMock()
    return TestClient(app)


def _empty_page() -> Any:
    return JobListResponse(items=[])


# --------------------------------------------------------------------------------------------------------------------
# AC1: schemas, paging math, scoping
# --------------------------------------------------------------------------------------------------------------------


def test_ac1_job_list_query_defaults_and_paginated_base():
    query = JobListQuery()
    assert issubclass(JobListQuery, PaginatedQuery)
    assert (query.cursor, query.limit) == (1, 25)
    assert query.order_by == "id"
    assert query.order == "desc"
    assert query.name is None
    assert query.status is None
    assert issubclass(JobListResponse, PaginatedResponse)
    assert set(JobListResponse.model_fields) == {
        "items",
        "total",
        "total_pages",
        "next_cursor",
        "previous_cursor",
    }


@pytest.mark.anyio
async def test_ac1_middle_page_math_items_limit_and_offset():
    rows = [_job_model(job_id=i) for i in (30, 29)]
    session = _session(total=45, rows=rows)

    res = await _list(session, cursor=2, limit=20)

    assert res.total == 45
    assert res.total_pages == 3
    assert res.next_cursor == 3
    assert res.previous_cursor == 1
    assert [job.id for job in res.items] == [30, 29]
    assert all(isinstance(job, Job) for job in res.items)
    page_sql = _page_sql(session)
    assert re.search(r"\bLIMIT 20\b", page_sql), page_sql
    assert re.search(r"\bOFFSET 20\b", page_sql), page_sql
    count_sql = _count_sql(session)
    assert "count(" in count_sql.lower()
    assert "LIMIT" not in count_sql and "OFFSET" not in count_sql


@pytest.mark.anyio
async def test_ac1_first_page_has_no_previous_cursor():
    session = _session(total=45, rows=[_job_model()])
    res = await _list(session, cursor=1, limit=20)
    assert (res.total_pages, res.next_cursor, res.previous_cursor) == (3, 2, None)
    page_sql = _page_sql(session)
    assert re.search(r"\bLIMIT 20\b", page_sql)
    assert not re.search(r"\bOFFSET [1-9]", page_sql), page_sql


@pytest.mark.anyio
async def test_ac1_last_page_has_no_next_cursor():
    session = _session(total=45, rows=[_job_model()])
    res = await _list(session, cursor=3, limit=20)
    assert (res.total_pages, res.next_cursor, res.previous_cursor) == (3, None, 2)
    assert re.search(r"\bOFFSET 40\b", _page_sql(session))


@pytest.mark.anyio
async def test_ac1_exact_multiple_of_limit():
    session = _session(total=40, rows=[_job_model()])
    res = await _list(session, cursor=2, limit=20)
    assert (res.total_pages, res.next_cursor, res.previous_cursor) == (2, None, 1)


@pytest.mark.anyio
async def test_ac1_cursor_past_end_clamps_previous_to_last_page():
    session = _session(total=45, rows=[])
    res = await _list(session, cursor=10, limit=20)
    assert res.items == []
    assert (res.total, res.total_pages, res.next_cursor, res.previous_cursor) == (45, 3, None, 3)
    assert re.search(r"\bOFFSET 180\b", _page_sql(session))


@pytest.mark.anyio
async def test_ac1_no_jobs_gives_zero_pages_and_no_cursors():
    session = _session(total=0, rows=[])
    res = await _list(session, cursor=2, limit=25)
    assert res.items == []
    assert (res.total, res.total_pages, res.next_cursor, res.previous_cursor) == (0, 0, None, None)


@pytest.mark.anyio
async def test_ac1_non_admin_scope_applies_to_count_and_page():
    session = _session(total=1, rows=[_job_model(user_id="u-1")])
    await _list(session, user_id="u-1")
    assert "jobs.user_id = 'u-1'" in _count_sql(session)
    assert "jobs.user_id = 'u-1'" in _page_sql(session)


@pytest.mark.anyio
async def test_ac1_admin_scope_has_no_user_filter():
    session = _session(total=1, rows=[_job_model(user_id="u-1")])
    await _list(session, user_id=None)
    assert "jobs.user_id =" not in _count_sql(session)
    assert "jobs.user_id =" not in _page_sql(session)
    assert "WHERE" not in _count_sql(session)
    assert "WHERE" not in _page_sql(session)


def test_ac1_router_forwards_parsed_query_and_owner_scope_for_non_admin():
    repo = AsyncMock()
    repo.list_jobs.return_value = _empty_page()

    resp = _build_client(OWNER, repo).get(
        "/job",
        params={
            "cursor": 2,
            "limit": 10,
            "order_by": "name",
            "order": "asc",
            "name": "Annot",
            "status": "running",
        },
    )

    assert resp.status_code == 200, resp.text
    repo.list_jobs.assert_awaited_once()
    args, kwargs = repo.list_jobs.await_args
    assert kwargs == {"user_id": "owner-1"}
    assert args == (
        JobListQuery(
            cursor=2,
            limit=10,
            order_by="name",
            order="asc",
            name="Annot",
            status=JobStatus.Running,
        ),
    )


def test_ac1_router_admin_sees_all_jobs_with_default_query():
    repo = AsyncMock()
    repo.list_jobs.return_value = _empty_page()

    resp = _build_client(ADMIN, repo).get("/job")

    assert resp.status_code == 200, resp.text
    repo.list_jobs.assert_awaited_once_with(JobListQuery(), user_id=None)


def test_ac1_router_response_has_paginated_shape():
    repo = AsyncMock()
    repo.list_jobs.return_value = JobListResponse(
        items=[_job(job_id=9)],
        total=45,
        total_pages=3,
        next_cursor=3,
        previous_cursor=1,
    )

    resp = _build_client(OWNER, repo).get("/job", params={"cursor": 2, "limit": 20})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"items", "total", "total_pages", "next_cursor", "previous_cursor"}
    assert (body["total"], body["total_pages"], body["next_cursor"], body["previous_cursor"]) == (45, 3, 3, 1)
    assert [item["id"] for item in body["items"]] == [9]


def test_ac1_openapi_list_operation_uses_paginated_query_and_response():
    spec = main_app.openapi()
    operation = spec["paths"]["/job"]["get"]
    params = {p["name"] for p in operation.get("parameters", [])}
    assert {"cursor", "limit", "order_by", "order", "name", "status"} <= params
    assert "offset" not in params
    response_schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert response_schema.get("$ref", "").endswith("/JobListResponse")
    props = spec["components"]["schemas"]["JobListResponse"]["properties"]
    assert {"items", "total", "total_pages", "next_cursor", "previous_cursor"} <= set(props)


# --------------------------------------------------------------------------------------------------------------------
# AC2: SQL sort order, nulls last, newest-id tiebreak
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("order", ["asc", "desc"])
async def test_ac2_order_by_id(order: str):
    session = _session(total=1, rows=[_job_model()])
    await _list(session, order_by="id", order=order)
    clause = _order_clause(_page_sql(session))
    assert clause.startswith(f"jobs.id {order.upper()}"), clause


@pytest.mark.anyio
async def test_ac2_default_sort_is_newest_id_first():
    session = _session(total=1, rows=[_job_model()])
    await _list(session)
    clause = _order_clause(_page_sql(session))
    assert clause.startswith("jobs.id DESC"), clause
    assert "created_at" not in clause


def _assert_direction_nulls_last_and_tiebreak(clause: str, order: str) -> None:
    assert f"{order.upper()} NULLS LAST" in clause, clause
    assert clause.endswith("jobs.id DESC"), clause
    if order == "desc":
        assert not re.search(r"\bASC\b", clause), clause
    else:
        assert re.search(r"\bASC NULLS LAST\b", clause), clause


@pytest.mark.anyio
@pytest.mark.parametrize("order", ["asc", "desc"])
async def test_ac2_order_by_name_is_case_insensitive(order: str):
    session = _session(total=1, rows=[_job_model()])
    await _list(session, order_by="name", order=order)
    clause = _order_clause(_page_sql(session))
    assert "lower(jobs.name)" in clause, clause
    _assert_direction_nulls_last_and_tiebreak(clause, order)


@pytest.mark.anyio
@pytest.mark.parametrize("order", ["asc", "desc"])
async def test_ac2_order_by_started_at_nulls_last(order: str):
    session = _session(total=1, rows=[_job_model()])
    await _list(session, order_by="started_at", order=order)
    clause = _order_clause(_page_sql(session))
    assert clause.startswith("jobs.started_at"), clause
    _assert_direction_nulls_last_and_tiebreak(clause, order)


@pytest.mark.anyio
@pytest.mark.parametrize("order", ["asc", "desc"])
async def test_ac2_order_by_status_ranks_running_waiting_failed_cancelled_completed(order: str):
    session = _session(total=1, rows=[_job_model()])
    await _list(session, order_by="status", order=order)
    clause = _order_clause(_page_sql(session))
    assert "CASE" in clause, clause
    assert "jobs.status" in clause, clause
    ranks = {name: int(rank) for name, rank in re.findall(r"WHEN \(?(?:jobs\.status = )?'(\w+)'\)? THEN (\d+)", clause)}
    assert set(ranks) == {"Running", "Waiting", "Failed", "Cancelled", "Completed"}, clause
    assert ranks["Running"] < ranks["Waiting"] < ranks["Failed"] < ranks["Cancelled"] < ranks["Completed"], ranks
    _assert_direction_nulls_last_and_tiebreak(clause, order)


@pytest.mark.anyio
@pytest.mark.parametrize("order", ["asc", "desc"])
async def test_ac2_order_by_elapsed_runs_to_now_for_unfinished_jobs(order: str):
    session = _session(total=1, rows=[_job_model()])
    await _list(session, order_by="elapsed", order=order)
    clause = _order_clause(_page_sql(session))
    assert "coalesce(jobs.completed_at," in clause, clause
    assert "now()" in clause or "CURRENT_TIMESTAMP" in clause, clause
    assert "- jobs.started_at" in clause, clause
    # now() only stands in for completed_at while the job is unfinished (Waiting or Running).
    guard = re.search(
        r"CASE\s+WHEN\s+\(?\s*jobs\.status\s+IN\s+\(([^)]*)\)\s*\)?\s+THEN\s+(?:now\(\)|CURRENT_TIMESTAMP)",
        clause,
    )
    assert guard is not None, f"elapsed must guard now() with jobs.status IN (...): {clause}"
    in_names = set(re.findall(r"'(\w+)'", guard.group(1)))
    assert in_names == {"Waiting", "Running"}, in_names
    for terminal in ("'Failed'", "'Cancelled'", "'Completed'"):
        assert terminal not in clause, f"{terminal} must not be part of the elapsed sort: {clause}"
    _assert_direction_nulls_last_and_tiebreak(clause, order)


@pytest.mark.anyio
@pytest.mark.parametrize("order", ["asc", "desc"])
async def test_ac2_order_by_progress_is_float_ratio_of_done_over_total(order: str):
    session = _session(total=1, rows=[_job_model()])
    await _list(session, order_by="progress", order=order)
    clause = _order_clause(_page_sql(session))
    assert "jobs.completed + jobs.failed" in clause, clause
    assert "jobs.total > 0" in clause, clause
    assert "/" in clause, clause
    assert re.search(r"AS (FLOAT|DOUBLE PRECISION|NUMERIC|REAL)\b", clause), f"progress must divide as float: {clause}"
    # A completed job with no items counts as fully done; anything else with total 0 has no progress.
    assert "'Completed'" in clause, clause
    assert "1.0" in clause and "0.0" in clause, clause
    _assert_direction_nulls_last_and_tiebreak(clause, order)


# --------------------------------------------------------------------------------------------------------------------
# AC3: name and status filters apply to total and items
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_ac3_name_filter_is_case_insensitive_literal_substring_in_count_and_page():
    session = _session(total=1, rows=[_job_model()])
    await _list(session, name="50%_off")
    for sql in (_count_sql(session), _page_sql(session)):
        assert "jobs.name ILIKE" in sql, sql
        assert "ESCAPE '/'" in sql, sql
        # ``%`` and ``_`` from the user are escaped, so they match literally.
        assert "50/%%/_off" in sql or "50/%/_off" in sql, sql


@pytest.mark.anyio
async def test_ac3_name_filter_escapes_the_escape_char_and_wildcards_in_count_and_page():
    session = _session(total=1, rows=[_job_model()])
    await _list(session, name="a/b_50%")
    for sql in (_count_sql(session), _page_sql(session)):
        assert "jobs.name ILIKE" in sql, sql
        assert "ESCAPE '/'" in sql, sql
        # ``/`` itself is doubled, then ``_`` and ``%`` are escaped (``%`` renders as ``%%`` with literal binds).
        assert "'a//b/_50/%%'" in sql, sql


@pytest.mark.anyio
async def test_ac3_empty_name_adds_no_name_condition_to_count_or_page():
    session = _session(total=4, rows=[_job_model()])
    res = await _list(session, name="")
    for sql in (_count_sql(session), _page_sql(session)):
        assert "ILIKE" not in sql, f"empty name must not filter: {sql}"
        assert "WHERE" not in sql, sql
    assert res.total == 4


def test_ac3_router_accepts_empty_name():
    repo = AsyncMock()
    repo.list_jobs.return_value = _empty_page()

    resp = _build_client(OWNER, repo).get("/job", params={"name": ""})

    assert resp.status_code == 200, resp.text
    repo.list_jobs.assert_awaited_once()


@pytest.mark.anyio
async def test_ac3_plain_name_filter_is_substring_match():
    session = _session(total=1, rows=[_job_model()])
    await _list(session, name="Annot")
    for sql in (_count_sql(session), _page_sql(session)):
        assert "jobs.name ILIKE" in sql, sql
        assert "'Annot'" in sql, sql
        # substring: wildcards on both sides of the user's value
        assert re.search(r"'%%?' \|\| 'Annot' \|\| '%%?'", sql) or "'%%Annot%%'" in sql or "'%Annot%'" in sql, sql


@pytest.mark.anyio
async def test_ac3_status_filter_in_count_and_page():
    session = _session(total=1, rows=[_job_model(status=JobStatus.Running)])
    await _list(session, status=JobStatus.Running)
    for sql in (_count_sql(session), _page_sql(session)):
        assert "jobs.status = 'Running'" in sql, sql


@pytest.mark.anyio
async def test_ac3_filters_combine_with_owner_scope_in_count_and_page():
    session = _session(total=1, rows=[_job_model(status=JobStatus.Failed)])
    await _list(session, user_id="u-1", name="x", status=JobStatus.Failed)
    for sql in (_count_sql(session), _page_sql(session)):
        assert "jobs.user_id = 'u-1'" in sql, sql
        assert "jobs.name ILIKE" in sql, sql
        assert "jobs.status = 'Failed'" in sql, sql


@pytest.mark.anyio
async def test_ac3_no_filters_means_no_name_or_status_condition():
    session = _session(total=1, rows=[_job_model()])
    await _list(session, user_id="u-1")
    for sql in (_count_sql(session), _page_sql(session)):
        assert "ILIKE" not in sql, sql
        assert "jobs.status =" not in sql, sql


@pytest.mark.anyio
async def test_ac3_filter_total_comes_from_count_query():
    session = _session(total=3, rows=[_job_model(job_id=1)])
    res = await _list(session, name="x", limit=5)
    assert res.total == 3
    assert res.total_pages == 1


def test_ac3_name_filter_max_length():
    assert JobListQuery(name="a" * 200).name == "a" * 200
    with pytest.raises(ValidationError):
        JobListQuery(name="a" * 201)


# --------------------------------------------------------------------------------------------------------------------
# AC4: invalid parameters are 422 and never reach the repository
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "params",
    [
        {"unknown": "1"},
        {"offset": "10"},
        {"order_by": "created_at"},
        {"order_by": "bogus"},
        {"order": "up"},
        {"order": "ASC"},
        {"status": "bogus"},
        {"cursor": "0"},
        {"cursor": "-1"},
        {"cursor": "1000001"},
        {"limit": "4"},
        {"limit": "101"},
        {"name": "a" * 201},
    ],
    ids=lambda p: "-".join(f"{k}={str(v)[:10]}" for k, v in p.items()),
)
def test_ac4_invalid_parameters_return_422_without_repository_call(params: dict[str, str]):
    repo = AsyncMock()
    repo.list_jobs.return_value = _empty_page()

    resp = _build_client(OWNER, repo).get("/job", params=params)

    assert resp.status_code == 422, resp.text
    repo.list_jobs.assert_not_awaited()


@pytest.mark.parametrize("params", [{"cursor": "1", "limit": "5"}, {"limit": "100"}, {"cursor": "1000000"}])
def test_ac4_boundary_values_are_accepted(params: dict[str, str]):
    repo = AsyncMock()
    repo.list_jobs.return_value = _empty_page()

    resp = _build_client(OWNER, repo).get("/job", params=params)

    assert resp.status_code == 200, resp.text
    repo.list_jobs.assert_awaited_once()


@pytest.mark.parametrize("field", ["order_by", "order", "status"])
def test_ac4_schema_rejects_unknown_values(field: str):
    with pytest.raises(ValidationError):
        JobListQuery(**{field: "bogus"})


def test_ac4_schema_forbids_extra_fields():
    with pytest.raises(ValidationError):
        JobListQuery(offset=10)


# --------------------------------------------------------------------------------------------------------------------
# AC5: UTC timestamps with Z in responses and job:update events, OpenAPI nullable anyOf
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["started_at", "completed_at"])
def test_ac5_openapi_marks_optional_timestamps_nullable_with_any_of(field: str):
    spec = main_app.openapi()
    prop = spec["components"]["schemas"]["Job"]["properties"][field]
    assert "nullable" not in prop, prop
    any_of = prop.get("anyOf")
    assert isinstance(any_of, list), prop
    assert {"type": "string", "format": "date-time"} in any_of, prop
    assert {"type": "null"} in any_of, prop


def test_ac5_list_response_timestamps_have_z_suffix():
    plus_one = datetime.timezone(datetime.timedelta(hours=1))
    repo = AsyncMock()
    repo.list_jobs.return_value = JobListResponse(
        items=[
            _job(
                job_id=9,
                created_at=datetime.datetime(2026, 12, 8, 12, 0),
                started_at=datetime.datetime(2026, 12, 8, 13, 0, tzinfo=plus_one),
                completed_at=None,
            )
        ],
        total=1,
        total_pages=1,
    )

    resp = _build_client(OWNER, repo).get("/job")

    assert resp.status_code == 200, resp.text
    item = resp.json()["items"][0]
    assert item["created_at"] == "2026-12-08T12:00:00Z"
    assert item["started_at"] == "2026-12-08T12:00:00Z"
    assert item["completed_at"] is None


def test_ac5_job_update_event_and_response_have_z_timestamps():
    plus_one = datetime.timezone(datetime.timedelta(hours=1))
    updated = _job(
        job_id=9,
        user_id="owner-1",
        created_at=datetime.datetime(2026, 12, 8, 10, 0),
        started_at=datetime.datetime(2026, 12, 8, 12, 30, tzinfo=plus_one),
        completed_at=datetime.datetime(2026, 12, 8, 12, 45),
    )
    repo = AsyncMock()
    repo.get.return_value = updated
    repo.update.return_value = updated
    redis = AsyncMock()
    redis.publish_message = AsyncMock(return_value=1)

    resp = _build_client(ADMIN, repo, redis).put("/job", json={"id": 9, "completed": 1})

    assert resp.status_code == 200, resp.text
    redis.publish_message.assert_awaited_once()
    message = redis.publish_message.await_args.args[1]
    assert message["type"] == "job:update"
    payload = message["payload"]
    assert payload["created_at"] == "2026-12-08T10:00:00Z"
    assert payload["started_at"] == "2026-12-08T11:30:00Z"
    assert payload["completed_at"] == "2026-12-08T12:45:00Z"
    body = resp.json()
    assert body["created_at"] == "2026-12-08T10:00:00Z"
    assert body["started_at"] == "2026-12-08T11:30:00Z"
    assert body["completed_at"] == "2026-12-08T12:45:00Z"
