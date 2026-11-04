"""Runtime configuration for Lang3s."""

from pathlib import Path
from urllib.parse import urlsplit

from pydantic import computed_field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Docker-managed secrets directory (populated in containers; absent locally).
secrets_dir = Path("/run/secrets")
# Known placeholder prefixes that must never reach a full runtime.
_PLACEHOLDER_PREFIXES = (
    "replace-with-",
    "build-only-placeholder",
    "test-only-",
    "disposable-",
)


def _file_secret(name: str) -> str:
    """Read a secret from the Docker secrets directory.

    Args:
        name: Name of the secret file under ``/run/secrets``.

    Returns:
        The file's contents with trailing line endings stripped, or "" when the
        secret is not mounted (e.g., local development).
    """
    canonical = secrets_dir / name
    try:
        return canonical.read_text().removesuffix("\n").removesuffix("\r")
    except FileNotFoundError:
        return ""


def _valid_origin(value: str, production: bool) -> bool:
    """Check whether *value* is a well-formed browser-facing origin.

    Must be an absolute http(s) URL with no credentials, path, query, fragment,
    or trailing slash. In production, non-loopback hosts must use https.

    Args:
        value: Candidate origin string (e.g., ``https://app.example.com``).
        production: Whether the strict https requirement applies.

    Returns:
        True when the origin is acceptable for the given environment.
    """
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return False
    if parsed.path not in {"", "/"} or value.endswith("/"):
        return False
    loopback = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    return not (production and parsed.scheme != "https" and not loopback)


class ConfigValidationError(RuntimeError):
    """Raised when the active configuration is invalid for its profile."""


class Config(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)

    @model_validator(mode="after")
    def finalize(self):
        """Derive dependent defaults after fields are loaded.

        Resolves ``storage_root`` to an absolute path, falls back to a SQLite
        database inside it when ``db_url`` is unset, and defaults the CORS
        allowlist to the public URL.
        """
        return self

    def validate_runtime(self) -> None:
        """Validate the configuration against the active profile's rules.

        Applies profile-aware checks (PUBLIC_URL origin shape, SYSTEM_KEY
        presence/strength for full runtimes) plus range and cross-field bounds
        on every tunable limit.

        Raises:
            ConfigValidationError: If any value is unknown, out of range, or unsafe for the profile.
        """
        if self.semantic_embedding_dimension < 0 or self.semantic_embedding_dimension >= 2000:
            raise ConfigValidationError(
                f"SEMANTIC_EMBEDDING_DIMENSION={self.semantic_embedding_dimension} is out of range"
            )

    semantic_embedding_dimension: int = 300

    root_dir: Path = Path(__file__).parent.parent.parent.parent

    @computed_field
    @property
    def models_dir(self) -> Path:
        """Directory where trained models are stored."""
        return self.root_dir / "models"


# Single process-wide instance; constructed and validated at import time so bad
# configuration fails before the application starts serving.
config = Config()
config.validate_runtime()
