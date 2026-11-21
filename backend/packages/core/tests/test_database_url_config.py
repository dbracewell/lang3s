"""DATABASE_URL must come from the environment or a Docker secret, never from a default in code."""

import importlib

import pytest

from lang3s.core.config import Config, ConfigValidationError

# `lang3s.core` re-exports the `config` instance, which shadows the module name on attribute
# access, so fetch the module itself to patch where Docker secrets are read from.
config_module = importlib.import_module("lang3s.core.config")


@pytest.fixture
def no_database_url(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(config_module, "secrets_dir", tmp_path)
    return tmp_path


def test_database_url_has_no_default(no_database_url):
    cfg = Config(_env_file=None)
    assert cfg.database_url is None


def test_require_database_url_raises_when_unset(no_database_url):
    cfg = Config(_env_file=None)
    with pytest.raises(ConfigValidationError, match="DATABASE_URL is not set"):
        cfg.require_database_url()


def test_database_url_is_read_from_environment(no_database_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:from-env@db:5432/lang3s")
    cfg = Config(_env_file=None)
    assert cfg.require_database_url() == "postgresql://app:from-env@db:5432/lang3s"


def test_database_url_is_read_from_docker_secret(no_database_url):
    (no_database_url / "DATABASE_URL").write_text("postgresql://app:from-secret@db:5432/lang3s\n")
    cfg = Config(_env_file=None)
    assert cfg.require_database_url() == "postgresql://app:from-secret@db:5432/lang3s"


def test_environment_overrides_docker_secret(no_database_url, monkeypatch):
    (no_database_url / "DATABASE_URL").write_text("postgresql://app:from-secret@db:5432/lang3s")
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:from-env@db:5432/lang3s")
    cfg = Config(_env_file=None)
    assert cfg.require_database_url() == "postgresql://app:from-env@db:5432/lang3s"


def test_database_url_is_masked_in_repr_and_dump(no_database_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:hunter2@db:5432/lang3s")
    cfg = Config(_env_file=None)
    assert "hunter2" not in repr(cfg)
    assert "hunter2" not in str(cfg.model_dump())


def test_placeholder_database_url_is_rejected(no_database_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "replace-with-database-url")
    cfg = Config(_env_file=None)
    with pytest.raises(ConfigValidationError, match="DATABASE_URL contains a placeholder"):
        cfg.validate_runtime()
