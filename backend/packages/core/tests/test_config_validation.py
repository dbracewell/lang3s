"""Unit tests for Config field validations."""

import importlib
import math
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from lang3s.core.config import Config

POSITIVE_INT_FIELDS = (
    "analytics_duckdb_threads",
    "analytics_max_concurrent_queries",
    "analytics_rebuild_batch_size",
    "kb_rebuild_batch_size",
    "annotation_num_workers",
    "keyword_extraction_keyword_count",
    "tagger_inference_batch_size",
    "embedder_inference_batch_size",
    "token_embedding_dimension",
    "topic_model_batch_size",
    "topic_model_reduced_dimension",
    "topic_model_min_support",
    "topic_model_min_document_count",
    "topic_model_merge_frequency",
    "agent_model_context_window",
)

POSITIVE_FLOAT_FIELDS = (
    "annotation_job_idle_timeout",
    "topic_model_finalize_timeout",
)

UNIT_INTERVAL_FLOAT_FIELDS = (
    "keyword_extraction_diversity",
    "ner_confidence_threshold",
    "topic_model_similarity_threshold",
    "topic_model_fixed_similarity_threshold",
    "topic_model_merge_similarity_threshold",
    "topic_model_merge_fixed_similarity_threshold",
)

NON_BLANK_STRING_FIELDS = (
    "annotation_queue_name",
    "topic_model_queue_name",
    "analytics_update_queue_name",
    "events_channel",
    "ontology_update_channel",
    "topic_model_finished_channel",
    "ner_model",
    "agent_model",
    "lora_agent_base_model",
)


def _make_config(**kwargs: Any) -> Config:
    return Config(_env_file=None, **kwargs)  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize("field", POSITIVE_INT_FIELDS)
def test_positive_int_fields_accept_one(field: str):
    cfg = _make_config(**{field: 1})
    assert getattr(cfg, field) == 1


@pytest.mark.parametrize("field", POSITIVE_INT_FIELDS)
@pytest.mark.parametrize("value", [0, -1])
def test_positive_int_fields_reject_non_positive(field: str, value: int):
    with pytest.raises(ValidationError):
        _make_config(**{field: value})


@pytest.mark.parametrize(("value", "expected"), [(None, 1), ("3", 3)])
def test_annotation_num_workers_defaults_to_one_and_reads_the_environment(
    monkeypatch: pytest.MonkeyPatch, value: str | None, expected: int
):
    """Story 183-backend-image, criterion 8."""
    monkeypatch.delenv("ANNOTATION_NUM_WORKERS", raising=False)
    if value is not None:
        monkeypatch.setenv("ANNOTATION_NUM_WORKERS", value)
    assert _make_config().annotation_num_workers == expected


@pytest.mark.parametrize("value", ["1.5", "two"])
def test_annotation_num_workers_rejects_non_integers(monkeypatch: pytest.MonkeyPatch, value: str):
    monkeypatch.setenv("ANNOTATION_NUM_WORKERS", value)
    with pytest.raises(ValidationError):
        _make_config()


@pytest.mark.parametrize("port", [1, 23000, 65535])
def test_main_api_port_accepts_valid_ports(port: int):
    cfg = _make_config(main_api_port=port)
    assert cfg.main_api_port == port


@pytest.mark.parametrize("port", [0, -1, 65536])
def test_main_api_port_rejects_out_of_range_ports(port: int):
    with pytest.raises(ValidationError):
        _make_config(main_api_port=port)


@pytest.mark.parametrize("field", POSITIVE_FLOAT_FIELDS)
@pytest.mark.parametrize("value", [0.001, 1.0, 300.0])
def test_positive_float_fields_accept_positive_finite(field: str, value: float):
    cfg = _make_config(**{field: value})
    assert getattr(cfg, field) == value


@pytest.mark.parametrize("field", POSITIVE_FLOAT_FIELDS)
@pytest.mark.parametrize("value", [0.0, -1.0, math.nan, math.inf, -math.inf])
def test_positive_float_fields_reject_non_positive_or_non_finite(field: str, value: float):
    with pytest.raises(ValidationError):
        _make_config(**{field: value})


@pytest.mark.parametrize("field", UNIT_INTERVAL_FLOAT_FIELDS)
@pytest.mark.parametrize("value", [0.0, 0.5, 1.0])
def test_unit_interval_fields_accept_bounds_and_interior(field: str, value: float):
    cfg = _make_config(**{field: value})
    assert getattr(cfg, field) == value


@pytest.mark.parametrize("field", UNIT_INTERVAL_FLOAT_FIELDS)
@pytest.mark.parametrize("value", [-0.01, 1.01, math.nan, math.inf, -math.inf])
def test_unit_interval_fields_reject_out_of_range_or_non_finite(field: str, value: float):
    with pytest.raises(ValidationError):
        _make_config(**{field: value})


@pytest.mark.parametrize("field", NON_BLANK_STRING_FIELDS)
@pytest.mark.parametrize("value", ["", "   ", "\t\n"])
def test_non_blank_string_fields_reject_empty_or_whitespace(field: str, value: str):
    with pytest.raises(ValidationError):
        _make_config(**{field: value})


@pytest.mark.parametrize("host", ["localhost", "redis-1", "127.0.0.1"])
def test_redis_host_accepts_valid_hostnames_and_ips(host: str):
    cfg = _make_config(redis_host=host)
    assert cfg.redis_host == host


@pytest.mark.parametrize("host", ["", "   ", "redis host", "redis\t1"])
def test_redis_host_rejects_empty_or_whitespace(host: str):
    with pytest.raises(ValidationError):
        _make_config(redis_host=host)


@pytest.mark.parametrize("url", ["http://lang3s_frontend:3000", "https://auth.example.com", "https://auth.example.com/base"])
def test_auth_url_accepts_valid_urls_without_trailing_slash(url: str):
    cfg = _make_config(auth_url=url)
    assert cfg.auth_url == url
    assert cfg.jwks_url == f"{url}/api/auth/jwks"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "http://localhost:3000/",
        "localhost:3000",
        "ftp://localhost:3000",
        "http://:3000",
        "http://localhost:0",
        "http://localhost:70000",
        "http://local host:3000",
    ],
)
def test_auth_url_rejects_invalid_or_trailing_slash_urls(url: str):
    with pytest.raises(ValidationError):
        _make_config(auth_url=url)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param(None, "http://lang3s_frontend:3000", id="unset"),
        pytest.param("", "http://lang3s_frontend:3000", id="empty"),
        pytest.param("https://lang3s.example.com", "https://lang3s.example.com", id="set"),
        pytest.param("https://lang3s.example.com/", "https://lang3s.example.com/", id="kept-exactly"),
    ],
)
def test_jwt_issuer_defaults_to_auth_url_and_does_not_change_jwks_url(
    monkeypatch: pytest.MonkeyPatch, value: str | None, expected: str
):
    """Story 181-multi-host-auth, criteria 4 and 8."""
    if value is None:
        monkeypatch.delenv("JWT_ISSUER", raising=False)
    else:
        monkeypatch.setenv("JWT_ISSUER", value)
    cfg = _make_config(auth_url="http://lang3s_frontend:3000")
    assert cfg.jwt_issuer == expected
    assert cfg.jwks_url == "http://lang3s_frontend:3000/api/auth/jwks"


@pytest.mark.parametrize("url", ["http://localhost:8000", "https://lora.example.com/v1/"])
def test_lora_agent_base_url_accepts_valid_http_urls(url: str):
    cfg = _make_config(lora_agent_base_url=url)
    assert cfg.lora_agent_base_url == url


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "localhost:8000",
        "ftp://localhost:8000",
        "http://:8000",
        "http://localhost:0",
        "http://localhost:70000",
        "http://local host:8000",
    ],
)
def test_lora_agent_base_url_rejects_invalid_urls(url: str):
    with pytest.raises(ValidationError):
        _make_config(lora_agent_base_url=url)


def test_agent_base_url_accepts_none_normalizes_empty_and_accepts_valid_url():
    assert _make_config(agent_base_url=None).agent_base_url is None
    assert _make_config(agent_base_url="").agent_base_url is None
    assert _make_config(agent_base_url="http://localhost:8000/v1").agent_base_url == "http://localhost:8000/v1"


@pytest.mark.parametrize(
    "url",
    [
        "   ",
        "localhost:8000/v1",
        "ftp://localhost:8000/v1",
        "http://:8000",
        "http://localhost:70000",
        "http://local host:8000",
    ],
)
def test_agent_base_url_rejects_whitespace_and_invalid_urls(url: str):
    with pytest.raises(ValidationError):
        _make_config(agent_base_url=url)


@pytest.mark.parametrize(
    "origins",
    [
        None,
        ["*"],
        ["http://localhost:5173", "https://app.example.com"],
    ],
)
def test_cors_allowed_origins_accepts_valid_origins(origins: list[str] | None):
    cfg = _make_config(cors_allowed_origins=origins)
    assert cfg.cors_allowed_origins == origins


@pytest.mark.parametrize(
    "origins",
    [
        [""],
        ["http://localhost:5173/"],
        ["http://localhost:5173/app"],
        ["http://localhost:5173?foo=bar"],
        ["http://localhost:5173#frag"],
        ["http://user:pass@localhost:5173"],
        ["localhost:5173"],
        ["ftp://localhost:5173"],
        ["http://local host:5173"],
    ],
)
def test_cors_allowed_origins_rejects_invalid_origins(origins: list[str]):
    with pytest.raises(ValidationError):
        _make_config(cors_allowed_origins=origins)


@pytest.mark.parametrize("dimension", [0, 384, 1999])
def test_semantic_embedding_dimension_accepts_supported_range(dimension: int):
    cfg = _make_config(semantic_embedding_dimension=dimension)
    assert cfg.semantic_embedding_dimension == dimension


@pytest.mark.parametrize("dimension", [-1, 2000])
def test_semantic_embedding_dimension_rejects_out_of_range(dimension: int):
    with pytest.raises(ValidationError):
        _make_config(semantic_embedding_dimension=dimension)


@pytest.mark.parametrize("value", ["512MB", "2GiB", "1.5GB", "100KB", "1TB", "4096B", "64MiB", "1KiB", "1TiB"])
def test_analytics_duckdb_memory_limit_accepts_positive_number_with_unit(value: str):
    assert _make_config(analytics_duckdb_memory_limit=value).analytics_duckdb_memory_limit == value


@pytest.mark.parametrize(
    "value",
    [
        "0GB",
        "-1GB",
        "0",
        "abc",
        "10",
        "",
        "0.0GB",
        "1gb",
        "512mb",
        "1 GB",
        " 1GB",
        "1GB ",
        "1GB\n",
        "1.GB",
        ".5GB",
        "\u0662GB",
    ],
)
def test_analytics_duckdb_memory_limit_rejects_invalid_values(value: str):
    with pytest.raises(ValidationError):
        _make_config(analytics_duckdb_memory_limit=value)


@pytest.mark.parametrize(
    ("secret_name", "secret_value"),
    [
        ("SYSTEM_KEY", "replace-with-system-key"),
        ("SYSTEM_KEY", "build-only-placeholder"),
        ("SYSTEM_KEY", "test-only-key"),
        ("SYSTEM_KEY", "disposable-key"),
        ("DATABASE_URL", "replace-with-database-url"),
        ("DATABASE_URL", "disposable-db-url"),
    ],
)
def test_placeholder_secret_from_secrets_dir_is_rejected_on_construction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, secret_name: str, secret_value: str
):
    config_module = importlib.import_module("lang3s.core.config")
    monkeypatch.delenv("SYSTEM_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(config_module, "secrets_dir", tmp_path)
    (tmp_path / secret_name).write_text(secret_value + "\n", encoding="utf-8")

    with pytest.raises(ValidationError, match=f"{secret_name} contains a placeholder"):
        Config(_env_file=None)
