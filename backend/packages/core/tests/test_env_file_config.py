"""Story 006-unified-env-file, criteria 3 and 4: ``Config()`` reads a dotenv file only via ``LANG3S_ENV_FILE``.

Criterion 3: when ``LANG3S_ENV_FILE`` names a file, ``Config()`` loads settings from it. A real environment variable
overrides the same name in the file, and a ``/run/secrets`` value is used only when neither sets the name.

Criterion 4: when ``LANG3S_ENV_FILE`` is unset, ``Config()`` reads no dotenv file, even if ``.env`` exists in the
working directory. When it names a missing file, ``Config()`` raises ``ConfigValidationError`` naming the path.

Every test runs from an empty temporary working directory, with ``secrets_dir`` pointed at an empty temporary folder,
so neither a developer's ``backend/.env`` nor a real ``/run/secrets`` mount can leak in.
"""

import importlib
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from lang3s.core.config import Config, ConfigValidationError

# `lang3s.core` re-exports the `config` instance, which shadows the module name on attribute
# access, so fetch the module itself to patch where Docker secrets are read from.
config_module = importlib.import_module("lang3s.core.config")

MANAGED_NAMES = (
    "LANG3S_ENV_FILE",
    "REDIS_HOST",
    "SYSTEM_KEY",
    "AGENT_API_KEY",
    "DATABASE_URL",
    "MAIN_API_PORT",
    "CORS_ALLOWED_ORIGINS",
)

MISSING_FILE_WORDING = "is not an existing file"


class Workspace:
    def __init__(self, cwd: Path, secrets: Path, files: Path) -> None:
        self.cwd = cwd
        self.secrets = secrets
        self.files = files

    def env_file(self, text: str, name: str = "root.env") -> Path:
        path = self.files / name
        path.write_text(text, encoding="utf-8")
        return path

    def secret(self, name: str, value: str) -> None:
        (self.secrets / name).write_text(value + "\n", encoding="utf-8")


@pytest.fixture
def ws(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Workspace:
    for name in MANAGED_NAMES:
        monkeypatch.delenv(name, raising=False)
    cwd = tmp_path / "cwd"
    secrets = tmp_path / "secrets"
    files = tmp_path / "files"
    for folder in (cwd, secrets, files):
        folder.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(config_module, "secrets_dir", secrets)
    return Workspace(cwd, secrets, files)


# --------------------------------------------------------------------------------------------------------------------
# Criterion 3: LANG3S_ENV_FILE is loaded; env > file > /run/secrets
# --------------------------------------------------------------------------------------------------------------------


def test_c3_loads_settings_from_the_file_named_by_lang3s_env_file(ws: Workspace, monkeypatch: pytest.MonkeyPatch):
    """criterion 3: a setting in the LANG3S_ENV_FILE file is loaded."""
    monkeypatch.setenv("LANG3S_ENV_FILE", str(ws.env_file("REDIS_HOST=from-file\n")))
    assert Config().redis_host == "from-file"


def test_c3_loads_several_settings_and_types_from_the_file(ws: Workspace, monkeypatch: pytest.MonkeyPatch):
    """criterion 3: all names in the file are loaded and validated like environment variables."""
    path = ws.env_file('REDIS_HOST=from-file\nMAIN_API_PORT=24000\nCORS_ALLOWED_ORIGINS=["http://localhost:5173"]\n')
    monkeypatch.setenv("LANG3S_ENV_FILE", str(path))
    cfg = Config()
    assert cfg.redis_host == "from-file"
    assert cfg.main_api_port == 24000
    assert cfg.cors_allowed_origins == ["http://localhost:5173"]


def test_c3_relative_lang3s_env_file_resolves_from_the_working_directory(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
):
    """criterion 3 (with 5): `LANG3S_ENV_FILE=../.env` run from a subfolder (as `backend/`) loads the parent's .env."""
    (ws.cwd / ".env").write_text("REDIS_HOST=from-parent\n", encoding="utf-8")
    sub = ws.cwd / "backend"
    sub.mkdir()
    monkeypatch.chdir(sub)
    monkeypatch.setenv("LANG3S_ENV_FILE", "../.env")
    assert Config().redis_host == "from-parent"


def test_c3_real_environment_variable_overrides_the_file(ws: Workspace, monkeypatch: pytest.MonkeyPatch):
    """criterion 3: a real environment variable beats the same name in the file."""
    monkeypatch.setenv("LANG3S_ENV_FILE", str(ws.env_file("REDIS_HOST=from-file\n")))
    monkeypatch.setenv("REDIS_HOST", "from-env")
    assert Config().redis_host == "from-env"


def test_c3_system_key_uses_the_secret_when_neither_env_nor_file_sets_it(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
):
    """criterion 3: the /run/secrets value is used only when neither the environment nor the file sets SYSTEM_KEY."""
    ws.secret("SYSTEM_KEY", "from-secret")
    monkeypatch.setenv("LANG3S_ENV_FILE", str(ws.env_file("REDIS_HOST=from-file\n")))
    assert Config().system_key.get_secret_value() == "from-secret"


def test_c3_system_key_file_beats_the_secret(ws: Workspace, monkeypatch: pytest.MonkeyPatch):
    """criterion 3: SYSTEM_KEY in the LANG3S_ENV_FILE file beats the /run/secrets value."""
    ws.secret("SYSTEM_KEY", "from-secret")
    monkeypatch.setenv("LANG3S_ENV_FILE", str(ws.env_file("SYSTEM_KEY=from-file\n")))
    assert Config().system_key.get_secret_value() == "from-file"


def test_c3_system_key_environment_beats_the_file_and_the_secret(ws: Workspace, monkeypatch: pytest.MonkeyPatch):
    """criterion 3: a real SYSTEM_KEY environment variable beats both the file and the secret."""
    ws.secret("SYSTEM_KEY", "from-secret")
    monkeypatch.setenv("LANG3S_ENV_FILE", str(ws.env_file("SYSTEM_KEY=from-file\n")))
    monkeypatch.setenv("SYSTEM_KEY", "from-env")
    assert Config().system_key.get_secret_value() == "from-env"


SECRET_URL = "postgresql://app:from-secret@db:5432/lang3s"
FILE_URL = "postgresql://app:from-file@db:5432/lang3s"
ENV_URL = "postgresql://app:from-env@db:5432/lang3s"


def test_c3_database_url_has_no_default_and_require_raises_when_unset(ws: Workspace):
    cfg = Config()
    assert cfg.database_url is None
    with pytest.raises(ConfigValidationError, match="DATABASE_URL is not set"):
        cfg.require_database_url()


def test_c3_database_url_uses_the_secret_when_neither_env_nor_file_sets_it(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
):
    """criterion 3: DATABASE_URL falls back to /run/secrets only when neither the environment nor the file sets it."""
    ws.secret("DATABASE_URL", SECRET_URL)
    monkeypatch.setenv("LANG3S_ENV_FILE", str(ws.env_file("REDIS_HOST=from-file\n")))
    assert Config().require_database_url() == SECRET_URL


def test_c3_database_url_file_beats_the_secret(ws: Workspace, monkeypatch: pytest.MonkeyPatch):
    """criterion 3: DATABASE_URL in the LANG3S_ENV_FILE file beats the /run/secrets value."""
    ws.secret("DATABASE_URL", SECRET_URL)
    monkeypatch.setenv("LANG3S_ENV_FILE", str(ws.env_file(f"DATABASE_URL={FILE_URL}\n")))
    assert Config().require_database_url() == FILE_URL


def test_c3_database_url_environment_beats_the_file_and_the_secret(ws: Workspace, monkeypatch: pytest.MonkeyPatch):
    """criterion 3: a real DATABASE_URL environment variable beats both the file and the secret."""
    ws.secret("DATABASE_URL", SECRET_URL)
    monkeypatch.setenv("LANG3S_ENV_FILE", str(ws.env_file(f"DATABASE_URL={FILE_URL}\n")))
    monkeypatch.setenv("DATABASE_URL", ENV_URL)
    assert Config().require_database_url() == ENV_URL


def test_c3_database_url_from_the_file_stays_masked(ws: Workspace, monkeypatch: pytest.MonkeyPatch):
    """criterion 3 (guard): a DATABASE_URL loaded from the file is still a SecretStr, masked in repr and dumps."""
    monkeypatch.setenv("LANG3S_ENV_FILE", str(ws.env_file("DATABASE_URL=postgresql://app:hunter2@db:5432/lang3s\n")))
    cfg = Config()
    assert cfg.require_database_url() == "postgresql://app:hunter2@db:5432/lang3s"
    assert "hunter2" not in repr(cfg)
    assert "hunter2" not in str(cfg.model_dump())


# --------------------------------------------------------------------------------------------------------------------
# Criterion 4: no LANG3S_ENV_FILE means no dotenv file; a missing file is an error naming the path
# --------------------------------------------------------------------------------------------------------------------


def test_c4_cwd_dotenv_is_ignored_when_lang3s_env_file_is_unset(ws: Workspace):
    """criterion 4: with LANG3S_ENV_FILE unset, a .env in the working directory is not read."""
    (ws.cwd / ".env").write_text("REDIS_HOST=from-cwd\n", encoding="utf-8")
    assert Config().redis_host == "localhost"


def test_c4_cwd_dotenv_secrets_are_ignored_when_lang3s_env_file_is_unset(ws: Workspace):
    """criterion 4: with LANG3S_ENV_FILE unset, secrets in a cwd .env do not leak into Config (secrets dir wins)."""
    (ws.cwd / ".env").write_text(f"SYSTEM_KEY=from-cwd\nDATABASE_URL={FILE_URL}\n", encoding="utf-8")
    ws.secret("SYSTEM_KEY", "from-secret")
    cfg = Config()
    assert cfg.system_key.get_secret_value() == "from-secret"
    assert cfg.database_url is None


def test_c4_missing_lang3s_env_file_raises_config_validation_error_naming_the_path(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
):
    """criterion 4: when LANG3S_ENV_FILE names a missing file, Config() raises ConfigValidationError with the path."""
    missing = ws.files / "does-not-exist.env"
    monkeypatch.setenv("LANG3S_ENV_FILE", str(missing))
    with pytest.raises(ConfigValidationError) as excinfo:
        Config()
    assert str(missing) in str(excinfo.value)
    assert MISSING_FILE_WORDING in str(excinfo.value)


def test_c4_missing_relative_lang3s_env_file_names_the_given_path(ws: Workspace, monkeypatch: pytest.MonkeyPatch):
    """criterion 4: a missing relative path (such as `../.env`) also raises, naming the path that was given."""
    monkeypatch.setenv("LANG3S_ENV_FILE", "../missing.env")
    with pytest.raises(ConfigValidationError) as excinfo:
        Config()
    assert "missing.env" in str(excinfo.value)
    assert MISSING_FILE_WORDING in str(excinfo.value)


def test_c4_missing_lang3s_env_file_is_not_silently_replaced_by_cwd_dotenv(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
):
    """criterion 4: a missing LANG3S_ENV_FILE is an error even when a cwd .env exists to fall back on."""
    (ws.cwd / ".env").write_text("REDIS_HOST=from-cwd\n", encoding="utf-8")
    missing = ws.files / "gone.env"
    monkeypatch.setenv("LANG3S_ENV_FILE", str(missing))
    with pytest.raises(ConfigValidationError, match="gone.env") as excinfo:
        Config()
    assert MISSING_FILE_WORDING in str(excinfo.value)


def test_c4_empty_lang3s_env_file_is_treated_as_unset(ws: Workspace, monkeypatch: pytest.MonkeyPatch):
    """criterion 4: `LANG3S_ENV_FILE=""` counts as unset: no error, and a cwd .env is still ignored."""
    (ws.cwd / ".env").write_text("REDIS_HOST=from-cwd\n", encoding="utf-8")
    monkeypatch.setenv("LANG3S_ENV_FILE", "")
    assert Config().redis_host == "localhost"


def test_c4_lang3s_env_file_naming_a_directory_raises_config_validation_error(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
):
    """criterion 4: LANG3S_ENV_FILE naming an existing directory (not a file) raises, naming the path."""
    folder = ws.files / "a-directory.env"
    folder.mkdir()
    monkeypatch.setenv("LANG3S_ENV_FILE", str(folder))
    with pytest.raises(ConfigValidationError) as excinfo:
        Config()
    assert str(folder) in str(excinfo.value)
    assert MISSING_FILE_WORDING in str(excinfo.value)


# --------------------------------------------------------------------------------------------------------------------
# Regression: Config(_env_file=None) still works and reads no file
# --------------------------------------------------------------------------------------------------------------------


def test_regression_env_file_none_reads_no_file_even_when_lang3s_env_file_is_set(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
):
    """regression (criteria 3/4): an explicit `_env_file=None` reads no dotenv file, overriding LANG3S_ENV_FILE."""
    (ws.cwd / ".env").write_text("REDIS_HOST=from-cwd\n", encoding="utf-8")
    monkeypatch.setenv("LANG3S_ENV_FILE", str(ws.env_file("REDIS_HOST=from-file\n")))
    assert Config(_env_file=None).redis_host == "localhost"


def test_regression_env_file_none_still_reads_environment_and_secrets(ws: Workspace, monkeypatch: pytest.MonkeyPatch):
    """regression: `_env_file=None` still reads real environment variables and the secrets dir."""
    ws.secret("SYSTEM_KEY", "from-secret")
    monkeypatch.setenv("REDIS_HOST", "from-env")
    cfg = Config(_env_file=None)
    assert cfg.redis_host == "from-env"
    assert cfg.system_key.get_secret_value() == "from-secret"


def test_regression_env_file_none_does_not_raise_when_lang3s_env_file_is_missing(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
):
    """regression (criterion 4): an explicit `_env_file=None` skips the missing-file check for LANG3S_ENV_FILE."""
    monkeypatch.setenv("LANG3S_ENV_FILE", str(ws.files / "does-not-exist.env"))
    assert Config(_env_file=None).redis_host == "localhost"


# --------------------------------------------------------------------------------------------------------------------
# Story 023-auth-claims-hardening, criterion 5: system_key is a SecretStr and never shows up in repr or dumps
# --------------------------------------------------------------------------------------------------------------------

RAW_SYSTEM_KEY = "s023-raw-system-key-0123456789abcdef"


def _assert_system_key_masked(cfg: Config, raw: str) -> None:
    assert raw not in repr(cfg)
    assert raw not in str(cfg)
    assert raw not in str(cfg.model_dump())
    assert raw not in cfg.model_dump_json()
    assert raw not in repr(cfg.system_key)
    assert raw not in str(cfg.system_key)


def test_s023_c5_system_key_from_the_environment_is_a_masked_secret(ws: Workspace, monkeypatch: pytest.MonkeyPatch):
    """story 023 criterion 5: SYSTEM_KEY from the environment is a SecretStr, masked in repr, str and dumps."""
    monkeypatch.setenv("SYSTEM_KEY", RAW_SYSTEM_KEY)
    cfg = Config()
    assert isinstance(cfg.system_key, SecretStr)
    assert cfg.system_key.get_secret_value() == RAW_SYSTEM_KEY
    _assert_system_key_masked(cfg, RAW_SYSTEM_KEY)


def test_s023_c5_system_key_from_the_env_file_is_a_masked_secret(ws: Workspace, monkeypatch: pytest.MonkeyPatch):
    """story 023 criterion 5: SYSTEM_KEY from the LANG3S_ENV_FILE file is a SecretStr, masked in repr and dumps."""
    monkeypatch.setenv("LANG3S_ENV_FILE", str(ws.env_file(f"SYSTEM_KEY={RAW_SYSTEM_KEY}\n")))
    cfg = Config()
    assert isinstance(cfg.system_key, SecretStr)
    assert cfg.system_key.get_secret_value() == RAW_SYSTEM_KEY
    _assert_system_key_masked(cfg, RAW_SYSTEM_KEY)


def test_s023_c5_system_key_from_the_secrets_dir_is_a_masked_secret(ws: Workspace):
    """story 023 criterion 5: SYSTEM_KEY from /run/secrets is a SecretStr, masked in repr and dumps."""
    ws.secret("SYSTEM_KEY", RAW_SYSTEM_KEY)
    cfg = Config()
    assert isinstance(cfg.system_key, SecretStr)
    assert cfg.system_key.get_secret_value() == RAW_SYSTEM_KEY
    _assert_system_key_masked(cfg, RAW_SYSTEM_KEY)


def test_s023_c5_system_key_defaults_to_an_empty_secret(ws: Workspace):
    """story 023 criterion 5 (edge): with no SYSTEM_KEY anywhere, system_key is still a SecretStr, holding ''."""
    cfg = Config()
    assert isinstance(cfg.system_key, SecretStr)
    assert cfg.system_key.get_secret_value() == ""


def test_s023_c5_system_key_passed_as_a_keyword_is_a_secret(ws: Workspace):
    """story 023 criterion 5: Config(system_key=...) coerces a plain string to a SecretStr."""
    cfg = Config(system_key=RAW_SYSTEM_KEY)
    assert isinstance(cfg.system_key, SecretStr)
    assert cfg.system_key.get_secret_value() == RAW_SYSTEM_KEY
    _assert_system_key_masked(cfg, RAW_SYSTEM_KEY)


def test_s023_c5_placeholder_system_key_still_fails_runtime_validation(ws: Workspace):
    """story 023 criterion 5: Config rejects a placeholder SYSTEM_KEY during validation."""
    with pytest.raises(ValidationError, match="SYSTEM_KEY"):
        Config(system_key="replace-with-real-key")


def test_s023_c5_real_system_key_passes_runtime_validation(ws: Workspace):
    """story 023 criterion 5 (control): a non-placeholder secret passes validation."""
    cfg = Config(system_key=RAW_SYSTEM_KEY)
    assert cfg.system_key.get_secret_value() == RAW_SYSTEM_KEY


# --------------------------------------------------------------------------------------------------------------------
# Story 182-optional-llm, criteria 4 and 5: agent_api_key is loaded like system_key and is masked
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["keyword", "env", "file", "secret", None])
def test_s182_agent_api_key_precedence_and_masking(ws: Workspace, monkeypatch: pytest.MonkeyPatch, source: str | None):
    """story 182 criteria 4 and 5: keyword > environment > LANG3S_ENV_FILE > /run/secrets > empty, always masked.

    Each case sets ``source`` and every source of lower precedence.
    """
    order = ["keyword", "env", "file", "secret"]
    active = order[order.index(source) :] if source else []
    if "secret" in active:
        ws.secret("AGENT_API_KEY", "raw-agent-key-secret")
    if "file" in active:
        monkeypatch.setenv("LANG3S_ENV_FILE", str(ws.env_file("AGENT_API_KEY=raw-agent-key-file\n")))
    if "env" in active:
        monkeypatch.setenv("AGENT_API_KEY", "raw-agent-key-env")
    cfg = Config(agent_api_key="raw-agent-key-keyword") if "keyword" in active else Config()

    assert isinstance(cfg.agent_api_key, SecretStr)
    assert cfg.agent_api_key.get_secret_value() == (f"raw-agent-key-{source}" if source else "")
    for printed in (repr(cfg), str(cfg), str(cfg.model_dump()), cfg.model_dump_json(), str(cfg.agent_api_key)):
        assert "raw-agent-key" not in printed
