"""Story 053-analytics-query-resource-limits: settings that bound analytics query resources.

AC1: ``Config`` has ``analytics_duckdb_threads`` (``ANALYTICS_DUCKDB_THREADS``, default 2),
``analytics_duckdb_memory_limit`` (``ANALYTICS_DUCKDB_MEMORY_LIMIT``, default ``"1GB"``) and
``analytics_max_concurrent_queries`` (``ANALYTICS_MAX_CONCURRENT_QUERIES``, default 4). Each is listed, commented out,
in the repo-root ``.env.example``.

AC5: zero or negative settings fail config validation. The memory limit must be a positive number followed by a
DuckDB unit (``B, KB, MB, GB, TB, KiB, MiB, GiB, TiB``).
"""

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from lang3s.core.config import Config

# tests -> core -> packages -> backend -> repo root
ENV_EXAMPLE = Path(__file__).resolve().parents[4] / ".env.example"

THREADS = "ANALYTICS_DUCKDB_THREADS"
MEMORY_LIMIT = "ANALYTICS_DUCKDB_MEMORY_LIMIT"
MAX_CONCURRENT = "ANALYTICS_MAX_CONCURRENT_QUERIES"
ENV_VARS = (THREADS, MEMORY_LIMIT, MAX_CONCURRENT)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    # Config reads a dotenv file only via LANG3S_ENV_FILE, so clear it to keep a developer's .env out.
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("LANG3S_ENV_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


# --------------------------------------------------------------------------------------------------------------------
# AC1: defaults
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_analytics_duckdb_threads_defaults_to_2(clean_env: Path):
    cfg = Config()
    assert cfg.analytics_duckdb_threads == 2
    assert isinstance(cfg.analytics_duckdb_threads, int)


def test_ac1_analytics_duckdb_memory_limit_defaults_to_1gb(clean_env: Path):
    cfg = Config()
    assert cfg.analytics_duckdb_memory_limit == "1GB"


def test_ac1_analytics_max_concurrent_queries_defaults_to_4(clean_env: Path):
    cfg = Config()
    assert cfg.analytics_max_concurrent_queries == 4
    assert isinstance(cfg.analytics_max_concurrent_queries, int)


# --------------------------------------------------------------------------------------------------------------------
# AC1: environment variables override the defaults
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_settings_read_their_environment_variables(clean_env: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(THREADS, "3")
    monkeypatch.setenv(MEMORY_LIMIT, "512MB")
    monkeypatch.setenv(MAX_CONCURRENT, "7")
    cfg = Config()
    assert cfg.analytics_duckdb_threads == 3
    assert cfg.analytics_duckdb_memory_limit == "512MB"
    assert cfg.analytics_max_concurrent_queries == 7


@pytest.mark.parametrize("value", ["512MB", "2GiB", "1.5GB", "100KB", "1TB", "4096B", "64MiB", "1KiB", "1TiB"])
def test_ac1_memory_limit_accepts_positive_number_with_duckdb_unit(
    clean_env: Path, monkeypatch: pytest.MonkeyPatch, value: str
):
    monkeypatch.setenv(MEMORY_LIMIT, value)
    assert Config().analytics_duckdb_memory_limit == value


def test_ac1_threads_and_concurrency_accept_one(clean_env: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(THREADS, "1")
    monkeypatch.setenv(MAX_CONCURRENT, "1")
    cfg = Config()
    assert cfg.analytics_duckdb_threads == 1
    assert cfg.analytics_max_concurrent_queries == 1


# --------------------------------------------------------------------------------------------------------------------
# AC1: listed, commented out, in .env.example
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ENV_VARS)
def test_ac1_setting_is_listed_commented_out_in_env_example(name: str):
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    pattern = re.compile(rf"^#\s*{name}=")
    assert any(pattern.match(line) for line in lines), f"expected a commented-out {name}= line in .env.example"


# --------------------------------------------------------------------------------------------------------------------
# AC5: zero, negative or malformed values fail validation
# --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value", ["0", "-1"])
def test_ac5_threads_zero_or_negative_fails_validation(clean_env: Path, monkeypatch: pytest.MonkeyPatch, value: str):
    monkeypatch.setenv(THREADS, value)
    with pytest.raises(ValidationError):
        Config()


@pytest.mark.parametrize("value", ["0", "-1"])
def test_ac5_max_concurrent_queries_zero_or_negative_fails_validation(
    clean_env: Path, monkeypatch: pytest.MonkeyPatch, value: str
):
    monkeypatch.setenv(MAX_CONCURRENT, value)
    with pytest.raises(ValidationError):
        Config()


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
        "\u0662GB",  # ARABIC-INDIC DIGIT TWO: only ASCII digits are a valid DuckDB number
    ],
)
def test_ac5_memory_limit_zero_negative_or_malformed_fails_validation(
    clean_env: Path, monkeypatch: pytest.MonkeyPatch, value: str
):
    monkeypatch.setenv(MEMORY_LIMIT, value)
    with pytest.raises(ValidationError):
        Config()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("analytics_duckdb_threads", 0),
        ("analytics_max_concurrent_queries", -3),
        ("analytics_duckdb_memory_limit", "0MB"),
    ],
)
def test_ac5_invalid_values_fail_validation_when_passed_by_field_name(clean_env: Path, field: str, value: object):
    with pytest.raises(ValidationError):
        Config(**{field: value})  # pyright: ignore[reportArgumentType]
