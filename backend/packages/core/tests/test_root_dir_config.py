"""Story 001: Config.root_dir has no developer-specific default.

It reads ROOT_DIR and, when that's unset, equals ``Path.cwd() / "filestore"``, computed each time ``Config()`` is
created (``default_factory``). The ``.env.example`` documents ROOT_DIR as a commented-out line; story
006-unified-env-file moved that file from ``backend/`` to the repo root.
"""

import re
from pathlib import Path

import pytest
from pydantic_core import PydanticUndefined

from lang3s.core.config import Config

# tests -> core -> packages -> backend -> repo root
ENV_EXAMPLE = Path(__file__).resolve().parents[4] / ".env.example"


@pytest.fixture
def no_root_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    # Config reads a dotenv file only via LANG3S_ENV_FILE, so clear it (and ROOT_DIR) to keep a developer's .env out.
    # Run from an empty directory because the root_dir default is computed from the working directory.
    monkeypatch.delenv("ROOT_DIR", raising=False)
    monkeypatch.delenv("LANG3S_ENV_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_root_dir_field_uses_default_factory_not_a_fixed_path():
    """root_dir has no developer-specific default; it is computed by a default_factory."""
    field = Config.model_fields["root_dir"]
    assert field.default is PydanticUndefined
    assert field.default_factory is not None


def test_root_dir_defaults_to_cwd_filestore_when_unset(no_root_dir: Path):
    """When ROOT_DIR is unset, root_dir equals Path.cwd() / "filestore"."""
    cfg = Config()
    assert cfg.root_dir == no_root_dir / "filestore"
    assert cfg.root_dir == Path.cwd() / "filestore"
    assert cfg.models_dir == no_root_dir / "filestore" / "models"


def test_root_dir_default_is_computed_each_time_config_is_created(
    no_root_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
):
    """The default is evaluated per Config() instance, not once at import time."""
    first = Config()
    other_dir = tmp_path_factory.mktemp("other-cwd")
    monkeypatch.chdir(other_dir)
    second = Config()

    assert first.root_dir == no_root_dir / "filestore"
    assert second.root_dir == other_dir / "filestore"
    assert first.root_dir != second.root_dir


def test_root_dir_reads_root_dir_environment_variable(no_root_dir: Path, monkeypatch: pytest.MonkeyPatch):
    """Config.root_dir reads the ROOT_DIR environment variable."""
    target = no_root_dir / "custom-store"
    monkeypatch.setenv("ROOT_DIR", str(target))
    cfg = Config()
    assert cfg.root_dir == target
    assert cfg.models_dir == target / "models"


def test_root_dir_env_var_need_not_exist(no_root_dir: Path, monkeypatch: pytest.MonkeyPatch):
    """A ROOT_DIR pointing at a missing directory is accepted (fresh checkout, no filestore)."""
    missing = no_root_dir / "does-not-exist"
    monkeypatch.setenv("ROOT_DIR", str(missing))
    cfg = Config()
    assert cfg.root_dir == missing
    assert not missing.exists()


def test_env_example_documents_root_dir_as_commented_out_line():
    """The repo-root .env.example documents ROOT_DIR as a commented-out line (story 006 criterion 1)."""
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert any(re.match(r"^#\s*ROOT_DIR=", line) for line in lines), "expected a '# ROOT_DIR=...' line"
    assert not any(re.match(r"^\s*ROOT_DIR=", line) for line in lines), "ROOT_DIR must stay commented out"
