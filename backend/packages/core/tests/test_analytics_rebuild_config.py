"""Story 059-analytics-rebuild-from-postgres: the batch size of an analytics rebuild is a setting.

AC2: ``Config`` has ``analytics_rebuild_batch_size`` (``ANALYTICS_REBUILD_BATCH_SIZE``, default 500), the most
documents a rebuild reads from Postgres per batch. It must be positive, and it is listed, commented out, in the
repo-root ``.env.example``.
"""

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from lang3s.core.config import Config

# tests -> core -> packages -> backend -> repo root
ENV_EXAMPLE = Path(__file__).resolve().parents[4] / ".env.example"

BATCH_SIZE = "ANALYTICS_REBUILD_BATCH_SIZE"


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    # Config reads a dotenv file only via LANG3S_ENV_FILE, so clear it to keep a developer's .env out.
    monkeypatch.delenv(BATCH_SIZE, raising=False)
    monkeypatch.delenv("LANG3S_ENV_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_ac2_analytics_rebuild_batch_size_defaults_to_500(clean_env: Path):
    cfg = Config()
    assert cfg.analytics_rebuild_batch_size == 500
    assert isinstance(cfg.analytics_rebuild_batch_size, int)


@pytest.mark.parametrize(("value", "expected"), [("1", 1), ("250", 250), ("10000", 10000)])
def test_ac2_analytics_rebuild_batch_size_reads_its_environment_variable(
    clean_env: Path, monkeypatch: pytest.MonkeyPatch, value: str, expected: int
):
    monkeypatch.setenv(BATCH_SIZE, value)
    assert Config().analytics_rebuild_batch_size == expected


@pytest.mark.parametrize("value", ["0", "-1", "-500", "abc", "1.5", ""])
def test_ac2_analytics_rebuild_batch_size_must_be_a_positive_integer(
    clean_env: Path, monkeypatch: pytest.MonkeyPatch, value: str
):
    monkeypatch.setenv(BATCH_SIZE, value)
    with pytest.raises(ValidationError):
        Config()


@pytest.mark.parametrize("value", [0, -3])
def test_ac2_analytics_rebuild_batch_size_zero_or_negative_fails_by_field_name(clean_env: Path, value: int):
    with pytest.raises(ValidationError):
        Config(analytics_rebuild_batch_size=value)  # pyright: ignore[reportCallIssue]


def test_ac2_analytics_rebuild_batch_size_is_listed_commented_out_in_env_example():
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    pattern = re.compile(rf"^#\s*{BATCH_SIZE}=")
    assert any(pattern.match(line) for line in lines), f"expected a commented-out {BATCH_SIZE}= line in .env.example"
