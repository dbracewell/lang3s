"""Story 073-storage-paths-from-root-dir: every storage path ``Config`` exposes is computed from ``root_dir``.

- AC1: ``Config.analytics_data_dir`` is ``root_dir / "analytics"``. ``ROOT_DIR`` moves it; with ``ROOT_DIR`` unset it
  is ``./filestore/analytics`` under the working directory. This replaces the ``ANALYTICS_DATA_DIR`` setting and the
  ``data/analytics`` default of story 050 AC1.
- AC2: ``ANALYTICS_DATA_DIR`` has no effect, the repo-root ``.env.example`` no longer lists it, and the comment above
  ``# ROOT_DIR=`` says analytics files live under ``<ROOT_DIR>/analytics``.
- AC3: ``models_dir``, ``adapters_dir`` and ``analytics_data_dir`` are all computed from ``root_dir``; none of them is
  an independently settable field.
"""

import re
from pathlib import Path
from typing import get_args

import pytest

from lang3s.core.config import Config

# tests -> core -> packages -> backend -> repo root
ENV_EXAMPLE = Path(__file__).resolve().parents[4] / ".env.example"

STORAGE_PATHS = ("models_dir", "adapters_dir", "analytics_data_dir")


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    # Config reads a dotenv file only via LANG3S_ENV_FILE, so clear it (and ROOT_DIR, ANALYTICS_DATA_DIR) to keep a
    # developer's .env out. Run from an empty directory because the root_dir default is computed from the cwd.
    monkeypatch.delenv("ROOT_DIR", raising=False)
    monkeypatch.delenv("ANALYTICS_DATA_DIR", raising=False)
    monkeypatch.delenv("LANG3S_ENV_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _env_example_lines() -> list[str]:
    return ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()


def _root_dir_comment_block() -> str:
    """The run of ``#`` comment lines directly above the ``# ROOT_DIR=`` line, without the line itself."""
    lines = _env_example_lines()
    index = next((i for i, line in enumerate(lines) if re.match(r"^#\s*ROOT_DIR=", line)), None)
    assert index is not None, "expected a '# ROOT_DIR=...' line in .env.example"
    block: list[str] = []
    for line in reversed(lines[:index]):
        if not line.startswith("#"):
            break
        block.insert(0, line)
    return "\n".join(block)


# --------------------------------------------------------------------------------------------------------------------
# AC1: analytics_data_dir is root_dir / "analytics"
# --------------------------------------------------------------------------------------------------------------------
def test_ac1_analytics_data_dir_defaults_to_cwd_filestore_analytics(clean_env: Path):
    cfg = Config()
    assert isinstance(cfg.analytics_data_dir, Path)
    assert cfg.analytics_data_dir == clean_env / "filestore" / "analytics"
    assert cfg.analytics_data_dir == Path.cwd() / "filestore" / "analytics"


def test_ac1_analytics_data_dir_is_no_longer_the_story_050_default(clean_env: Path):
    assert Config().analytics_data_dir != Path("data/analytics")


def test_ac1_root_dir_env_var_moves_analytics_data_dir(clean_env: Path, monkeypatch: pytest.MonkeyPatch):
    target = clean_env / "custom-store"
    monkeypatch.setenv("ROOT_DIR", str(target))
    cfg = Config()
    assert cfg.analytics_data_dir == target / "analytics"


def test_ac1_root_dir_argument_moves_analytics_data_dir(clean_env: Path):
    target = clean_env / "store"
    assert Config(root_dir=target).analytics_data_dir == target / "analytics"


def test_ac1_assigning_root_dir_moves_analytics_data_dir(clean_env: Path):
    cfg = Config()
    target = clean_env / "moved"
    cfg.root_dir = target
    assert cfg.analytics_data_dir == target / "analytics"


# --------------------------------------------------------------------------------------------------------------------
# AC2: ANALYTICS_DATA_DIR has no effect and is gone from .env.example
# --------------------------------------------------------------------------------------------------------------------
def test_ac2_analytics_data_dir_env_var_is_ignored_without_root_dir(clean_env: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ANALYTICS_DATA_DIR", str(clean_env / "elsewhere"))
    cfg = Config()
    assert cfg.analytics_data_dir == cfg.root_dir / "analytics"
    assert cfg.analytics_data_dir == clean_env / "filestore" / "analytics"


def test_ac2_analytics_data_dir_env_var_is_ignored_with_root_dir(clean_env: Path, monkeypatch: pytest.MonkeyPatch):
    root = clean_env / "store"
    monkeypatch.setenv("ROOT_DIR", str(root))
    monkeypatch.setenv("ANALYTICS_DATA_DIR", str(clean_env / "elsewhere"))
    cfg = Config()
    assert cfg.analytics_data_dir == root / "analytics"


def test_ac2_env_example_does_not_list_analytics_data_dir():
    offending = [line for line in _env_example_lines() if re.match(r"^\s*#?\s*ANALYTICS_DATA_DIR\s*=", line)]
    assert not offending, f".env.example must not list ANALYTICS_DATA_DIR: {offending}"


def test_ac2_env_example_does_not_mention_analytics_data_dir_at_all():
    assert "ANALYTICS_DATA_DIR" not in ENV_EXAMPLE.read_text(encoding="utf-8")


def test_ac2_env_example_root_dir_comment_says_analytics_live_under_root_dir():
    block = _root_dir_comment_block()
    assert "<ROOT_DIR>/analytics" in block, f"ROOT_DIR comment must mention <ROOT_DIR>/analytics, got:\n{block}"


# --------------------------------------------------------------------------------------------------------------------
# AC3: every stored-file path is computed from root_dir
# --------------------------------------------------------------------------------------------------------------------
def test_ac3_all_storage_paths_live_under_root_dir_argument(clean_env: Path):
    root = clean_env / "store"
    cfg = Config(root_dir=root)
    assert cfg.models_dir == root / "models"
    assert cfg.adapters_dir == root / "models" / "adapters"
    assert cfg.analytics_data_dir == root / "analytics"


def test_ac3_all_storage_paths_live_under_root_dir_env_var(clean_env: Path, monkeypatch: pytest.MonkeyPatch):
    root = clean_env / "env-store"
    monkeypatch.setenv("ROOT_DIR", str(root))
    cfg = Config()
    for name in STORAGE_PATHS:
        path = getattr(cfg, name)
        assert path.is_relative_to(root), f"{name}={path} is not under ROOT_DIR={root}"


def test_ac3_all_storage_paths_live_under_default_root_dir(clean_env: Path):
    cfg = Config()
    for name in STORAGE_PATHS:
        path = getattr(cfg, name)
        assert path.is_relative_to(clean_env / "filestore"), f"{name}={path} is not under the default root_dir"


@pytest.mark.parametrize("name", STORAGE_PATHS)
def test_ac3_storage_path_is_not_an_input_field(name: str):
    assert name not in Config.model_fields, f"{name} must be computed from root_dir, not a settable field"
    assert name in Config.model_computed_fields, f"{name} must be a computed field"


@pytest.mark.parametrize("name", STORAGE_PATHS)
def test_ac3_storage_path_env_var_has_no_effect(clean_env: Path, monkeypatch: pytest.MonkeyPatch, name: str):
    """Setting MODELS_DIR, ADAPTERS_DIR or ANALYTICS_DATA_DIR does not move a storage path away from root_dir."""
    root = clean_env / "store"
    expected = Config(root_dir=root)
    monkeypatch.setenv("ROOT_DIR", str(root))
    monkeypatch.setenv(name.upper(), str(clean_env / "elsewhere"))
    assert getattr(Config(), name) == getattr(expected, name)


def _is_path_annotation(annotation: object) -> bool:
    return annotation is Path or Path in get_args(annotation)


def test_ac3_root_dir_is_the_only_path_setting():
    """No other Config field holds a path, so every stored-file location must derive from root_dir."""
    path_fields = {name for name, field in Config.model_fields.items() if _is_path_annotation(field.annotation)}
    assert path_fields == {"root_dir"}


@pytest.mark.parametrize("name", STORAGE_PATHS)
def test_ac3_storage_path_cannot_be_passed_to_config(clean_env: Path, name: str):
    root = clean_env / "store"
    cfg = Config(root_dir=root, **{name: clean_env / "elsewhere"})
    assert getattr(cfg, name).is_relative_to(root)
