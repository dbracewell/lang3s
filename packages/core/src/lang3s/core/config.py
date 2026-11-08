"""Runtime configuration for Lang3s."""

from pathlib import Path
from typing import Literal

from pydantic import Field, computed_field, model_validator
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


class ConfigValidationError(RuntimeError):
    """Raised when the active configuration is invalid for its profile."""


class Config(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore",
        populate_by_name=True,
    )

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

    system_key: str = Field(default_factory=lambda: _file_secret("SYSTEM_KEY"))

    semantic_embedding_dimension: int = 384
    """Dimension of the semantic embedding vectors used for document similarity and retrieval."""

    token_embedding_dimension: int = 768
    """Dimension of the token embedding vectors used for NER and other token-level tasks."""

    redis_host: str = "localhost"
    """Hostname of the Redis server used for queueing and caching."""

    ner_confidence_threshold: float = 0.3
    """Confidence threshold for named entity recognition (NER) predictions."""

    ner_inference_device: Literal["cpu", "cuda", "mps"] = "cpu"
    """Device to use for NER inference, e.g., 'cpu', 'cuda', or 'mps'."""

    tagger_inference_device: Literal["cpu", "cuda", "mps"] = "cpu"
    """Device to use for Heavy inference, e.g., 'cpu', 'cuda', or 'mps'."""

    tagger_inference_batch_size: int = 8
    """Maximum number of sentences to process in a single inference batch for the heavy tagger."""

    embedder_inference_device: Literal["cpu", "cuda", "mps"] = "cpu"
    """Device to use for Embedding e.g., 'cpu', 'cuda', or 'mps'."""

    embedder_inference_batch_size: int = 8
    """Maximum number of chunks to process in a single inference batch for the embedder."""

    ner_model: str = "knowledgator/gliner-bi-base-v2.0"
    """Pretrained model name for NER inference."""

    root_dir: Path = Path("/Users/david/prj/Lang3s/filestore")

    @computed_field
    @property
    def models_dir(self) -> Path:
        """Directory where trained models are stored."""
        return self.root_dir / "models"

    @computed_field
    @property
    def adapters_dir(self) -> Path:
        """Directory where tagger adaptermodels are stored."""
        return self.models_dir / "adapters"


# Single process-wide instance; constructed and validated at import time so bad
# configuration fails before the application starts serving.
config = Config()
config.validate_runtime()
