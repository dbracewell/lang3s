"""Story 050-annotation-parquet-snapshots AC1: ``Config.analytics_data_dir`` sets the root for analytics files.

It reads ``ANALYTICS_DATA_DIR`` and defaults to ``data/analytics``. The repo-root ``.env.example`` lists it.
"""

import re
from pathlib import Path

import pytest

from lang3s.core.config import Config

# tests -> core -> packages -> backend -> repo root
ENV_EXAMPLE = Path(__file__).resolve().parents[4] / ".env.example"


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    # Config reads a dotenv file only via LANG3S_ENV_FILE, so clear it to keep a developer's .env out.
    monkeypatch.delenv("ANALYTICS_DATA_DIR", raising=False)
    monkeypatch.delenv("LANG3S_ENV_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_ac1_analytics_data_dir_defaults_to_data_analytics(clean_env: Path):
    cfg = Config()
    assert isinstance(cfg.analytics_data_dir, Path)
    assert cfg.analytics_data_dir == Path("data/analytics")


def test_ac1_analytics_data_dir_reads_environment_variable(clean_env: Path, monkeypatch: pytest.MonkeyPatch):
    target = clean_env / "analytics-root"
    monkeypatch.setenv("ANALYTICS_DATA_DIR", str(target))
    cfg = Config()
    assert cfg.analytics_data_dir == target


def test_ac1_analytics_data_dir_is_listed_in_env_example():
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    assert any(re.match(r"^#?\s*ANALYTICS_DATA_DIR=", line) for line in lines), "expected an ANALYTICS_DATA_DIR= line"
