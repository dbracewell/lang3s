"""Story 094-job-list-pagination AC5: ``Job`` timestamps are normalised to UTC and serialise with a ``Z`` suffix.

Naive values are read as UTC, aware values are converted to UTC, and ``None`` stays ``None``.
"""

import datetime
from types import SimpleNamespace
from typing import Any

import pytest

from lang3s.core.schema import Job, JobStatus, JobType

UTC = datetime.timezone.utc
PLUS_ONE = datetime.timezone(datetime.timedelta(hours=1))
MINUS_FIVE = datetime.timezone(datetime.timedelta(hours=-5))
TIMESTAMP_FIELDS = ("created_at", "started_at", "completed_at")


def _job(**times: Any) -> Job:
    values: dict[str, Any] = {
        "id": 1,
        "name": "Job 1",
        "status": JobStatus.Running,
        "type_": JobType.Annotation,
        "user_id": "u-1",
        "total": 0,
        "completed": 0,
        "failed": 0,
        "created_at": datetime.datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
    }
    values.update(times)
    return Job(**values)


@pytest.mark.parametrize("field", TIMESTAMP_FIELDS)
def test_ac5_naive_timestamp_is_read_as_utc(field: str):
    job = _job(**{field: datetime.datetime(2026, 12, 8, 12, 0)})
    value = getattr(job, field)
    assert value == datetime.datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    assert value.tzinfo is not None
    assert value.utcoffset() == datetime.timedelta(0)


@pytest.mark.parametrize("field", TIMESTAMP_FIELDS)
def test_ac5_aware_timestamp_is_converted_to_utc(field: str):
    job = _job(**{field: datetime.datetime(2026, 12, 8, 13, 0, tzinfo=PLUS_ONE)})
    value = getattr(job, field)
    assert value.utcoffset() == datetime.timedelta(0)
    assert value.replace(tzinfo=None) == datetime.datetime(2026, 12, 8, 12, 0)


@pytest.mark.parametrize("field", TIMESTAMP_FIELDS)
def test_ac5_negative_offset_converts_across_midnight(field: str):
    job = _job(**{field: datetime.datetime(2026, 12, 8, 22, 30, tzinfo=MINUS_FIVE)})
    assert getattr(job, field).replace(tzinfo=None) == datetime.datetime(2026, 12, 9, 3, 30)
    assert job.model_dump(mode="json")[field] == "2026-12-09T03:30:00Z"


@pytest.mark.parametrize("field", ["started_at", "completed_at"])
def test_ac5_missing_optional_timestamps_stay_none(field: str):
    job = _job(**{field: None})
    assert getattr(job, field) is None
    assert job.model_dump(mode="json")[field] is None


def test_ac5_optional_timestamps_default_to_none():
    job = _job()
    assert job.started_at is None
    assert job.completed_at is None


def test_ac5_json_dump_ends_with_z_for_naive_and_aware_values():
    job = _job(
        created_at=datetime.datetime(2026, 12, 8, 12, 0),
        started_at=datetime.datetime(2026, 12, 8, 13, 0, tzinfo=PLUS_ONE),
        completed_at=datetime.datetime(2026, 12, 8, 12, 30, tzinfo=UTC),
    )
    dumped = job.model_dump(mode="json")
    assert dumped["created_at"] == "2026-12-08T12:00:00Z"
    assert dumped["started_at"] == "2026-12-08T12:00:00Z"
    assert dumped["completed_at"] == "2026-12-08T12:30:00Z"
    assert '"started_at":"2026-12-08T12:00:00Z"' in job.model_dump_json()


def test_ac5_iso_string_with_offset_is_converted():
    job = _job(started_at="2026-12-08T13:00:00+01:00")
    assert job.model_dump(mode="json")["started_at"] == "2026-12-08T12:00:00Z"


def test_ac5_from_attributes_normalises_orm_values():
    row = SimpleNamespace(
        id=2,
        name="Row",
        status=JobStatus.Completed,
        type_=JobType.Other,
        user_id="u-2",
        total=1,
        completed=1,
        failed=0,
        created_at=datetime.datetime(2026, 12, 8, 9, 0),
        started_at=datetime.datetime(2026, 12, 8, 11, 0, tzinfo=PLUS_ONE),
        completed_at=datetime.datetime(2026, 12, 8, 10, 15),
        metadata_json={},
    )
    dumped = Job.model_validate(row).model_dump(mode="json")
    assert dumped["created_at"] == "2026-12-08T09:00:00Z"
    assert dumped["started_at"] == "2026-12-08T10:00:00Z"
    assert dumped["completed_at"] == "2026-12-08T10:15:00Z"
