"""Config.root_dir and computed storage paths (models_dir, adapters_dir, analytics_data_dir)."""

from pathlib import Path
from typing import get_args

import pytest
from pydantic_core import PydanticUndefined

from lang3s.core.config import Config

STORAGE_PATHS = ("models_dir", "adapters_dir", "analytics_data_dir")


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.delenv("ROOT_DIR", raising=False)
    monkeypatch.delenv("ANALYTICS_DATA_DIR", raising=False)
    monkeypatch.delenv("LANG3S_ENV_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_root_dir_uses_dynamic_default_factory(
    clean_env: Path, monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
):
    field = Config.model_fields["root_dir"]
    assert field.default is PydanticUndefined
    assert field.default_factory is not None

    first = Config()
    other_dir = tmp_path_factory.mktemp("other-cwd")
    monkeypatch.chdir(other_dir)
    second = Config()

    assert first.root_dir == clean_env / "filestore"
    assert second.root_dir == other_dir / "filestore"
    assert first.root_dir != second.root_dir


def test_root_dir_env_var_accepts_nonexistent_path_and_moves_storage_paths(
    clean_env: Path, monkeypatch: pytest.MonkeyPatch
):
    target = clean_env / "does-not-exist"
    monkeypatch.setenv("ROOT_DIR", str(target))
    cfg = Config()
    assert cfg.root_dir == target
    assert not target.exists()
    assert cfg.models_dir == target / "models"
    assert cfg.adapters_dir == target / "models" / "adapters"
    assert cfg.analytics_data_dir == target / "analytics"


def test_assigning_root_dir_moves_analytics_data_dir(clean_env: Path):
    cfg = Config()
    target = clean_env / "moved"
    cfg.root_dir = target
    assert cfg.analytics_data_dir == target / "analytics"


@pytest.mark.parametrize("name", STORAGE_PATHS)
def test_storage_path_is_computed_and_ignores_env_and_init_overrides(
    clean_env: Path, monkeypatch: pytest.MonkeyPatch, name: str
):
    assert name not in Config.model_fields
    assert name in Config.model_computed_fields

    root = clean_env / "store"
    expected = Config(root_dir=root)
    monkeypatch.setenv("ROOT_DIR", str(root))
    monkeypatch.setenv(name.upper(), str(clean_env / "elsewhere"))
    assert getattr(Config(), name) == getattr(expected, name)

    cfg = Config(root_dir=root, **{name: clean_env / "elsewhere"})
    assert getattr(cfg, name).is_relative_to(root)


def test_root_dir_is_the_only_path_setting():
    path_fields = {
        name
        for name, field in Config.model_fields.items()
        if field.annotation is Path or Path in get_args(field.annotation)
    }
    assert path_fields == {"root_dir"}
