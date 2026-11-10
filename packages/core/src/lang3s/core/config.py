"""Runtime configuration management for the Lang3s framework.

Loads application settings from environment variables and Docker secret mounts
using Pydantic Settings. Validates configuration constraints at import time
to prevent misconfigured runtimes from starting up.
"""

from pathlib import Path
from typing import Literal

from pydantic import Field, computed_field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Standard directory where Docker secrets are mounted inside containers; absent in local dev.
secrets_dir = Path("/run/secrets")

# Known placeholder prefixes that indicate an unconfigured secret and must never reach production.
_PLACEHOLDER_PREFIXES = (
    "replace-with-",
    "build-only-placeholder",
    "test-only-",
    "disposable-",
)


def _file_secret(name: str) -> str:
    """Read a secret file mounted under the Docker secrets directory.

    Attempts to read ``/run/secrets/<name>`` and strips any trailing newlines.
    If the file is not present (such as during local development or unit testing),
    an empty string is returned as a safe fallback.

    Args:
        name: Name of the secret file under ``/run/secrets``.

    Returns:
        The secret string with trailing line endings removed, or "" if not found.
    """
    canonical = secrets_dir / name
    try:
        return canonical.read_text().removesuffix("\n").removesuffix("\r")
    except FileNotFoundError:
        # Secret not mounted; fallback gracefully for local or test environments
        return ""


class ConfigValidationError(RuntimeError):
    """Raised when runtime configuration validation fails or constraints are violated."""


class Config(BaseSettings):
    """Environment-backed settings configuration for the Lang3s runtime.

    Settings can be overridden via environment variables matching field names
    (case-insensitive).
    """

    model_config = SettingsConfigDict(
        extra="ignore",  # Ignore any unrecognized environment variables
        populate_by_name=True,  # Allow population by field name or alias
    )

    @model_validator(mode="after")
    def finalize(self) -> "Config":
        """Post-validation hook to inspect or finalize the loaded settings instance.

        Returns:
            The validated and finalized Config instance.
        """
        return self

    def validate_runtime(self) -> None:
        """Validate runtime invariants across configured settings.

        Checks that vector dimensions fall within supported bounds (0 <= dim < 2000).

        Raises:
            ConfigValidationError: If semantic_embedding_dimension is negative or >= 2000.
        """
        if self.semantic_embedding_dimension < 0 or self.semantic_embedding_dimension >= 2000:
            raise ConfigValidationError(
                f"SEMANTIC_EMBEDDING_DIMENSION={self.semantic_embedding_dimension} is out of range"
            )

    # System API key, loaded by default from Docker secret /run/secrets/SYSTEM_KEY if present.
    system_key: str = Field(default_factory=lambda: _file_secret("SYSTEM_KEY"))

    # Vector dimensions
    semantic_embedding_dimension: int = 384
    """Dimension of the semantic embedding vectors used for document similarity and retrieval."""

    token_embedding_dimension: int = 768
    """Dimension of the token embedding vectors used for NER and other token-level tasks."""

    # Infrastructure endpoints
    redis_host: str = "localhost"
    """Hostname or IP address of the Redis server used for queueing, caching, and pub/sub."""

    # Model inference settings
    ner_confidence_threshold: float = 0.3
    """Confidence threshold [0.0, 1.0] for named entity recognition (NER) predictions."""

    ner_inference_device: Literal["cpu", "cuda", "mps"] = "cpu"
    """Hardware acceleration device to use for NER inference ('cpu', 'cuda', or 'mps')."""

    tagger_inference_device: Literal["cpu", "cuda", "mps"] = "cpu"
    """Hardware acceleration device to use for heavy tagging inference ('cpu', 'cuda', or 'mps')."""

    tagger_inference_batch_size: int = 8
    """Maximum number of sentences to process in a single inference batch for the heavy tagger."""

    embedder_inference_device: Literal["cpu", "cuda", "mps"] = "cpu"
    """Hardware acceleration device to use for embedding inference ('cpu', 'cuda', or 'mps')."""

    embedder_inference_batch_size: int = 8
    """Maximum number of chunks to process in a single inference batch for the embedder."""

    ner_model: str = "knowledgator/gliner-bi-base-v2.0"
    """Pretrained Hugging Face model identifier or local path for NER inference."""

    # Storage paths
    root_dir: Path = Path("/Users/david/prj/Lang3s/filestore")
    """Root storage directory for files, artifacts, and persisted model checkpoints."""

    @computed_field
    @property
    def models_dir(self) -> Path:
        """Directory path where trained and downloaded models are stored.

        Returns:
            Path resolving to `<root_dir>/models`.
        """
        return self.root_dir / "models"

    @computed_field
    @property
    def adapters_dir(self) -> Path:
        """Directory path where tagger adapter models and fine-tuned checkpoints are stored.

        Returns:
            Path resolving to `<root_dir>/models/adapters`.
        """
        return self.models_dir / "adapters"


# Single process-wide singleton instance; constructed and validated at import time
# so that any configuration errors surface immediately before service startup.
config = Config()
config.validate_runtime()
