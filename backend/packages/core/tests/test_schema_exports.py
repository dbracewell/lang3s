"""Story 048: the annotation request limits are exported from ``lang3s.core.schema``."""

import importlib

EXPECTED_FILES_LIMIT = 500
EXPECTED_TOTAL_CHARS_LIMIT = 50_000_000


def _schema():
    return importlib.import_module("lang3s.core.schema")


def test_limits_importable_from_public_schema_package():
    # AC1: the public package exposes both limits.
    from lang3s.core.schema import MAX_ANNOTATE_FILES_PER_REQUEST, MAX_ANNOTATE_TOTAL_CHARS  # noqa: F401


def test_limits_listed_in_dunder_all():
    # AC1: both names are part of the public API surface.
    schema = _schema()
    assert "MAX_ANNOTATE_FILES_PER_REQUEST" in schema.__all__
    assert "MAX_ANNOTATE_TOTAL_CHARS" in schema.__all__


def test_star_import_exposes_limits():
    # AC1: ``__all__`` drives star imports, so both names arrive through it.
    namespace: dict[str, object] = {}
    exec("from lang3s.core.schema import *", namespace)
    assert namespace["MAX_ANNOTATE_FILES_PER_REQUEST"] == EXPECTED_FILES_LIMIT
    assert namespace["MAX_ANNOTATE_TOTAL_CHARS"] == EXPECTED_TOTAL_CHARS_LIMIT


def test_exported_limits_are_the_validator_objects():
    # AC2: the exports are the same objects defined next to JobAnnotateRequest.
    from lang3s.core.schema import _job

    schema = _schema()
    assert schema.MAX_ANNOTATE_FILES_PER_REQUEST is _job.MAX_ANNOTATE_FILES_PER_REQUEST
    assert schema.MAX_ANNOTATE_TOTAL_CHARS is _job.MAX_ANNOTATE_TOTAL_CHARS


def test_exported_limit_values():
    # AC2: today's limits are 500 files and 50,000,000 total characters.
    schema = _schema()
    assert schema.MAX_ANNOTATE_FILES_PER_REQUEST == EXPECTED_FILES_LIMIT
    assert schema.MAX_ANNOTATE_TOTAL_CHARS == EXPECTED_TOTAL_CHARS_LIMIT


def test_job_annotate_request_files_max_length_matches_export():
    # AC2: JobAnnotateRequest validates ``files`` against the exported limit.
    schema = _schema()
    field = schema.JobAnnotateRequest.model_fields["files"]
    max_lengths = [m.max_length for m in field.metadata if getattr(m, "max_length", None) is not None]
    assert max_lengths == [schema.MAX_ANNOTATE_FILES_PER_REQUEST]
