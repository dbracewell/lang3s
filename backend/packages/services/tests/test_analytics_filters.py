"""Story 056-analytics-shared-annotation-filters: annotation filters are defined and applied in one place.

Interface under test (agreed design), package ``lang3s.services.domain.analytics``:

- ``schemas.AnnotationFilter(BaseModel)``: ``type: str | None = None`` and
  ``job_id: int | None = Field(None, ge=1, le=2**31 - 1)``. ``schemas.AnnotationCountsQuery`` subclasses it and adds
  ``group_by`` and ``limit``. ``AnnotationCountsQuery.annotation_filter()`` returns a plain ``AnnotationFilter``
  (exactly that class) holding only the filter fields.
- ``sources.annotations(con, root, filters: AnnotationFilter | None = None)``: for every field in
  ``type(filters).model_fields``, raises ``ValueError`` when the table has no column of that name (even if the value is
  ``None``), and otherwise filters ``t[name] == ibis.literal(value)`` when the value is not ``None``. Returns ``None``
  when no published files exist, whatever the filters.
- ``repository.AnalyticsRepository.annotation_counts`` passes ``query.annotation_filter()`` to
  ``sources.annotations`` and applies no filters of its own.

Fixture data (``annotations/job_id=N/part.parquet``; tuples are ``(type, value, mapping)`` x count)::

    job 1: (entity, PERSON, m1) x3, (entity, ORG, None) x2, (token, the, None) x1   -> 6 rows
    job 2: (entity, LOC, m2) x2, (token, the, None) x2                             -> 4 rows

No models, GPU, network or database are used.
"""

import inspect
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import ibis
import ibis.expr.types as ir
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from pydantic import ValidationError

from lang3s.services.apps.main import app as main_app
from lang3s.services.domain.analytics import schemas
from lang3s.services.domain.analytics import sources as sources_module
from lang3s.services.domain.analytics.repository import AnalyticsRepository
from lang3s.services.domain.analytics.snapshots import ANNOTATION_SCHEMA

Spec = list[tuple[str | None, str | None, str | None, int]]
JOBS: dict[int, Spec] = {
    1: [("entity", "PERSON", "m1", 3), ("entity", "ORG", None, 2), ("token", "the", None, 1)],
    2: [("entity", "LOC", "m2", 2), ("token", "the", None, 2)],
}
TOTAL_ROWS = 10

# OpenAPI parameters of analyticsAnnotationCounts, captured from main before this story.
EXPECTED_OPENAPI_PARAMETERS: list[dict[str, Any]] = [
    {
        "name": "group_by",
        "in": "query",
        "required": True,
        "schema": {
            "type": "array",
            "items": {"$ref": "#/components/schemas/AnnotationGroupBy"},
            "minItems": 1,
            "maxItems": 3,
            "title": "Group By",
        },
    },
    {
        "name": "type",
        "in": "query",
        "required": False,
        "schema": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Type"},
    },
    {
        "name": "job_id",
        "in": "query",
        "required": False,
        "schema": {
            "anyOf": [{"type": "integer", "maximum": 2147483647, "minimum": 1}, {"type": "null"}],
            "title": "Job Id",
        },
    },
    {
        "name": "limit",
        "in": "query",
        "required": False,
        "schema": {"type": "integer", "maximum": 1000, "minimum": 1, "default": 100, "title": "Limit"},
    },
]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# --------------------------------------------------------------------------------------------------------------------
# Fixture helpers
# --------------------------------------------------------------------------------------------------------------------
def _write_parquet(path: Path, job_id: int, spec: Spec) -> None:
    """Write one Parquet file with the snapshot schema (no ``job_id`` column: it comes from the Hive partition)."""
    columns: dict[str, list[Any]] = {name: [] for name in ANNOTATION_SCHEMA.names}
    i = 0
    for type_, value, mapping, n in spec:
        for _ in range(n):
            columns["annotation_id"].append(f"j{job_id}-a{i}")
            columns["document_id"].append(f"j{job_id}-d{i % 2}")
            columns["sentence_id"].append(f"j{job_id}-s{i}")
            columns["type"].append(type_)
            columns["value"].append(value)
            columns["mapping"].append(mapping)
            columns["content"].append(f"content {i}")
            columns["normalized"].append(f"normalized {i}")
            columns["metadata_json"].append("{}")
            i += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pydict(columns, schema=ANNOTATION_SCHEMA), path)


def _populate(root: Path, jobs: dict[int, Spec] = JOBS) -> Path:
    for job_id, spec in jobs.items():
        _write_parquet(root / "annotations" / f"job_id={job_id}" / "part.parquet", job_id, spec)
    return root


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return _populate(tmp_path)


@pytest.fixture
def con() -> Iterator[Any]:
    backend = ibis.duckdb.connect()
    yield backend
    backend.disconnect()


def _filter(**kwargs: Any) -> Any:
    return schemas.AnnotationFilter(**kwargs)


def _scan(con: Any, root: Path, filters: Any) -> ir.Table:
    table = sources_module.annotations(con, root, filters)
    assert table is not None
    return table


def _triples(table: ir.Table) -> list[tuple[int, str | None, str | None, str | None]]:
    rows = table.to_pyarrow().to_pylist()
    return sorted(
        ((int(r["job_id"]), r["type"], r["value"], r["mapping"]) for r in rows),
        key=lambda t: (t[0], str(t[1]), str(t[2]), str(t[3])),
    )


def _openapi_parameters() -> list[dict[str, Any]]:
    spec = main_app.openapi()
    for path_item in spec["paths"].values():
        for operation in path_item.values():
            if isinstance(operation, dict) and operation.get("operationId") == "analyticsAnnotationCounts":
                return operation.get("parameters", [])
    raise AssertionError("analyticsAnnotationCounts not found in the app OpenAPI spec")


# --------------------------------------------------------------------------------------------------------------------
# AC1: AnnotationFilter model, AnnotationCountsQuery extends it, OpenAPI unchanged
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_annotation_filter_defaults_are_none():
    f = _filter()
    assert f.type is None
    assert f.job_id is None


def test_ac1_annotation_filter_has_exactly_type_and_job_id_fields():
    assert set(schemas.AnnotationFilter.model_fields) == {"type", "job_id"}


def test_ac1_annotation_filter_accepts_type_alone():
    f = _filter(type="entity")
    assert f.type == "entity"
    assert f.job_id is None


@pytest.mark.parametrize("job_id", [1, 2, 2**31 - 2, 2**31 - 1])
def test_ac1_annotation_filter_accepts_job_id_bounds(job_id: int):
    assert _filter(job_id=job_id).job_id == job_id


@pytest.mark.parametrize("job_id", [0, -1, 2**31, 2**63])
def test_ac1_annotation_filter_rejects_out_of_range_job_id(job_id: int):
    with pytest.raises(ValidationError):
        _filter(job_id=job_id)


def test_ac1_annotation_filter_rejects_non_integer_job_id():
    with pytest.raises(ValidationError):
        _filter(job_id="abc")


def test_ac1_annotation_counts_query_extends_annotation_filter():
    assert issubclass(schemas.AnnotationCountsQuery, schemas.AnnotationFilter)


def test_ac1_annotation_counts_query_keeps_filter_validation():
    with pytest.raises(ValidationError):
        schemas.AnnotationCountsQuery(group_by=["type"], job_id=0)
    with pytest.raises(ValidationError):
        schemas.AnnotationCountsQuery(group_by=["type"], job_id=2**31)
    query = schemas.AnnotationCountsQuery(group_by=["type"], job_id=2**31 - 1, type="entity")
    assert query.job_id == 2**31 - 1
    assert query.type == "entity"


def test_ac1_annotation_filter_projection_is_a_plain_annotation_filter():
    query = schemas.AnnotationCountsQuery(group_by=["type", "value"], type="entity", job_id=7, limit=5)

    f = query.annotation_filter()

    assert type(f) is schemas.AnnotationFilter
    assert f.type == "entity"
    assert f.job_id == 7
    assert f.model_dump() == {"type": "entity", "job_id": 7}


def test_ac1_annotation_filter_projection_without_filters_is_all_none():
    f = schemas.AnnotationCountsQuery(group_by=["type"]).annotation_filter()

    assert type(f) is schemas.AnnotationFilter
    assert f.model_dump() == {"type": None, "job_id": None}


def test_ac1_annotation_filter_projection_is_defined_on_the_base_and_inherited():
    class _OtherQuery(schemas.AnnotationFilter):
        top: int = 5

    assert "annotation_filter" in schemas.AnnotationFilter.__dict__

    f = _OtherQuery(type="entity", job_id=3, top=9).annotation_filter()

    assert type(f) is schemas.AnnotationFilter
    assert f.type == "entity"
    assert f.job_id == 3
    assert f.model_dump() == {"type": "entity", "job_id": 3}
    assert not hasattr(f, "top")


def test_ac1_openapi_parameters_of_annotation_counts_are_unchanged():
    params = _openapi_parameters()

    assert len(params) == len(EXPECTED_OPENAPI_PARAMETERS)
    assert {p["name"]: p for p in params} == {p["name"]: p for p in EXPECTED_OPENAPI_PARAMETERS}


# --------------------------------------------------------------------------------------------------------------------
# AC2: filters are applied in sources with Ibis literals; the repository applies none of its own
# --------------------------------------------------------------------------------------------------------------------
def test_ac2_repository_source_contains_no_filter_code():
    source = inspect.getsource(AnalyticsRepository.annotation_counts)

    # Guard against a vacuous scan: the method must exist and delegate to sources.annotations.
    assert source.strip()
    assert "sources.annotations" in source
    assert ".filter(" not in source
    assert "ibis.literal" not in source
    assert "query.type" not in source
    assert "query.job_id" not in source


def test_ac2_sources_uses_ibis_literals_and_no_raw_sql():
    source = inspect.getsource(sources_module)

    assert "ibis.literal" in source
    assert "raw_sql" not in source
    assert ".sql(" not in source


@pytest.mark.anyio
async def test_ac2_repository_passes_the_query_filters_to_sources(root: Path, monkeypatch: pytest.MonkeyPatch):
    real = sources_module.annotations
    seen: list[Any] = []

    def spy(con: Any, root_: Path, *args: Any, **kwargs: Any) -> Any:
        filters = args[0] if args else kwargs.get("filters")
        seen.append(filters)
        return real(con, root_, *args, **kwargs)

    monkeypatch.setattr(sources_module, "annotations", spy)
    query = schemas.AnnotationCountsQuery(group_by=["type"], type="entity", job_id=1)

    await AnalyticsRepository(root).annotation_counts(query)

    assert len(seen) == 1
    assert type(seen[0]) is schemas.AnnotationFilter
    assert seen[0] == query.annotation_filter()
    assert seen[0].model_dump() == {"type": "entity", "job_id": 1}


@pytest.mark.anyio
async def test_ac2_repository_does_not_filter_rows_itself(root: Path, monkeypatch: pytest.MonkeyPatch):
    # The spy ignores the filters; if the repository filtered on its own, the counts would still be filtered.
    real = sources_module.annotations

    def unfiltered(con: Any, root_: Path, *args: Any, **kwargs: Any) -> Any:
        return real(con, root_)

    monkeypatch.setattr(sources_module, "annotations", unfiltered)
    query = schemas.AnnotationCountsQuery(group_by=["type"], type="entity", job_id=1)

    response = await AnalyticsRepository(root).annotation_counts(query)

    assert response.rows == [{"type": "entity", "count": 7}, {"type": "token", "count": 3}]


@pytest.mark.parametrize(
    "value",
    ["entity' OR '1'='1", "entity'; DROP TABLE annotations; --", 'entity" OR "1"="1', "%", "entity%"],
)
def test_ac2_type_filter_is_a_literal_not_sql(root: Path, con: Any, value: str):
    assert _scan(con, root, _filter(type=value)).count().execute() == 0


def test_ac2_type_filter_with_quote_matches_literally(tmp_path: Path, con: Any):
    _populate(tmp_path, jobs={1: [("O'Brien", "x", None, 2), ("entity", "y", None, 1)]})

    table = _scan(con, tmp_path, _filter(type="O'Brien"))

    assert _triples(table) == [(1, "O'Brien", "x", None), (1, "O'Brien", "x", None)]


# --------------------------------------------------------------------------------------------------------------------
# AC3: each filter alone, both together, and no filter, on small Parquet fixtures
# --------------------------------------------------------------------------------------------------------------------
def test_ac3_type_filter_alone(root: Path, con: Any):
    table = _scan(con, root, _filter(type="token"))

    assert _triples(table) == [(1, "token", "the", None)] + [(2, "token", "the", None)] * 2


def test_ac3_job_id_filter_alone(root: Path, con: Any):
    table = _scan(con, root, _filter(job_id=2))

    assert _triples(table) == [(2, "entity", "LOC", "m2")] * 2 + [(2, "token", "the", None)] * 2


def test_ac3_type_and_job_id_filters_together(root: Path, con: Any):
    table = _scan(con, root, _filter(type="entity", job_id=1))

    assert _triples(table) == [(1, "entity", "ORG", None)] * 2 + [(1, "entity", "PERSON", "m1")] * 3


def test_ac3_no_filter_with_none_returns_every_row(root: Path, con: Any):
    assert _scan(con, root, None).count().execute() == TOTAL_ROWS


def test_ac3_no_filter_with_empty_annotation_filter_returns_every_row(root: Path, con: Any):
    assert _scan(con, root, _filter()).count().execute() == TOTAL_ROWS


def test_ac3_filters_argument_is_keyword_compatible(root: Path, con: Any):
    table = sources_module.annotations(con, root, filters=_filter(job_id=1))

    assert table is not None
    assert table.count().execute() == 6


def test_ac3_filtered_table_keeps_all_columns(root: Path, con: Any):
    table = _scan(con, root, _filter(type="entity", job_id=1))

    assert set(ANNOTATION_SCHEMA.names) <= set(table.columns)
    assert "job_id" in table.columns


@pytest.mark.parametrize(
    "kwargs",
    [{"type": "missing"}, {"job_id": 3}, {"type": "token", "job_id": 99}, {"type": "Entity"}],
)
def test_ac3_filters_matching_nothing_return_an_empty_table(root: Path, con: Any, kwargs: dict[str, Any]):
    table = sources_module.annotations(con, root, _filter(**kwargs))

    assert table is not None, "a filter that matches nothing must return an empty table, not None"
    assert table.count().execute() == 0


@pytest.mark.parametrize("kwargs", [{}, {"type": "entity"}, {"job_id": 1}, {"type": "entity", "job_id": 1}])
def test_ac3_no_published_files_returns_none_whatever_the_filters(tmp_path: Path, con: Any, kwargs: dict[str, Any]):
    assert sources_module.annotations(con, tmp_path, _filter(**kwargs)) is None


# --------------------------------------------------------------------------------------------------------------------
# AC4: a filter field with no matching column is rejected, never silently ignored
# --------------------------------------------------------------------------------------------------------------------
def test_ac4_subclass_field_without_column_is_rejected_when_unset(root: Path, con: Any):
    class _Extra(schemas.AnnotationFilter):
        nonexistent: str | None = None

    with pytest.raises(ValueError, match="nonexistent"):
        sources_module.annotations(con, root, _Extra())


def test_ac4_subclass_field_without_column_is_rejected_when_set(root: Path, con: Any):
    class _Extra(schemas.AnnotationFilter):
        nonexistent: str | None = None

    with pytest.raises(ValueError, match="nonexistent"):
        sources_module.annotations(con, root, _Extra(nonexistent="x", type="entity"))


def test_ac4_full_counts_query_is_rejected_by_sources(root: Path, con: Any):
    # group_by and limit are not annotation columns, which is why the repository passes query.annotation_filter().
    with pytest.raises(ValueError, match="group_by"):
        sources_module.annotations(con, root, schemas.AnnotationCountsQuery(group_by=["type"]))


def test_ac4_subclass_field_with_matching_column_is_applied(root: Path, con: Any):
    class _WithMapping(schemas.AnnotationFilter):
        mapping: str | None = None

    table = _scan(con, root, _WithMapping(mapping="m2"))

    assert _triples(table) == [(2, "entity", "LOC", "m2")] * 2


def test_ac4_subclass_field_is_combined_with_inherited_filters(root: Path, con: Any):
    class _WithValue(schemas.AnnotationFilter):
        value: str | None = None

    table = _scan(con, root, _WithValue(value="the", job_id=2))

    assert _triples(table) == [(2, "token", "the", None)] * 2


def test_ac4_subclass_field_with_column_and_none_value_does_not_filter(root: Path, con: Any):
    class _WithMapping(schemas.AnnotationFilter):
        mapping: str | None = None

    assert _scan(con, root, _WithMapping()).count().execute() == TOTAL_ROWS
