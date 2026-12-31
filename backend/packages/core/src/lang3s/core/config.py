"""Runtime configuration management for the Lang3s framework.

Loads application settings from environment variables, an optional dotenv file named by
``LANG3S_ENV_FILE``, and Docker secret mounts using Pydantic Settings. Validates configuration
constraints at import time to prevent misconfigured runtimes from starting up.
"""

import re
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationInfo, computed_field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# DuckDB memory limit: a number (integer or decimal) followed by a DuckDB unit.
_DUCKDB_MEMORY_LIMIT = re.compile(r"([0-9]+(?:\.[0-9]+)?)(B|KB|MB|GB|TB|KiB|MiB|GiB|TiB)")

# Standard directory where Docker secrets are mounted inside containers; absent in local dev.
secrets_dir = Path("/run/secrets")

# Known placeholder prefixes that indicate an unconfigured secret and must never reach production.
_PLACEHOLDER_PREFIXES = (
    "replace-with-",
    "build-only-placeholder",
    "test-only-",
    "disposable-",
)


def _validate_http_url(value: str, field_name: str, *, allow_trailing_slash: bool = True) -> str:
    """Validate that a string is an HTTP or HTTPS URL with a valid hostname and optional port.

    Args:
        value: Raw URL string to validate.
        field_name: Setting name included in validation error messages.
        allow_trailing_slash: Whether a trailing ``/`` is permitted.

    Returns:
        The validated URL string unchanged.

    Raises:
        ValueError: If the URL is empty, contains whitespace, uses a non-HTTP(S) scheme,
            lacks a hostname, has an out-of-range port, or has a disallowed trailing slash.
    """
    if not value or any(ch.isspace() for ch in value):
        raise ValueError(f"{field_name} must be a non-empty URL without whitespace")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"{field_name} must be an http:// or https:// URL with a hostname")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"{field_name} has an invalid port") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError(f"{field_name} port must be between 1 and 65535")
    if not allow_trailing_slash and value.endswith("/"):
        raise ValueError(f"{field_name} must not have a trailing slash")
    return value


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


def _optional_file_secret(name: str) -> SecretStr | None:
    """Read a Docker secret as a ``SecretStr``, or ``None`` when it isn't mounted or is empty.

    Args:
        name: Name of the secret file under ``/run/secrets``.

    Returns:
        The secret wrapped in ``SecretStr`` so it's masked in reprs and logs, or ``None``.
    """
    value = _file_secret(name)
    return SecretStr(value) if value else None


class ConfigValidationError(RuntimeError):
    """Raised when runtime configuration validation fails or constraints are violated."""


class _EnvFileSettings(BaseSettings):
    """Bootstrap settings that read only ``LANG3S_ENV_FILE`` from the real environment."""

    model_config = SettingsConfigDict(extra="ignore")

    lang3s_env_file: str | None = None


def _lang3s_env_file() -> Path | None:
    """Return the dotenv path named by ``LANG3S_ENV_FILE``, or ``None`` when it is unset or empty.

    Relative paths resolve from the working directory.

    Raises:
        ConfigValidationError: If ``LANG3S_ENV_FILE`` is not an existing file.
    """
    name = _EnvFileSettings().lang3s_env_file
    if not name:
        return None
    path = Path(name)
    if not path.is_file():
        raise ConfigValidationError(f"LANG3S_ENV_FILE is not an existing file: {name}")
    return path


class Config(BaseSettings):
    """Environment-backed settings configuration for the Lang3s runtime.

    Each setting comes from, highest precedence first: init keyword arguments, environment
    variables matching field names (case-insensitive), the dotenv file named by
    ``LANG3S_ENV_FILE`` (read each time ``Config()`` is created), Docker secrets under
    ``/run/secrets`` (for fields that read them), and finally the field default. When
    ``LANG3S_ENV_FILE`` is unset no dotenv file is read, and ``Config(_env_file=None)`` never
    reads one.
    """

    model_config = SettingsConfigDict(
        extra="ignore",  # Ignore any unrecognized environment variables
        populate_by_name=True,  # Allow population by field name or alias
        env_file_encoding="utf-8",  # Use UTF-8 encoding for the LANG3S_ENV_FILE dotenv file
    )

    def __init__(self, **values: Any) -> None:
        """Create the settings, loading the ``LANG3S_ENV_FILE`` dotenv file unless ``_env_file`` is given.

        Raises:
            ConfigValidationError: If ``LANG3S_ENV_FILE`` is not an existing file.
        """
        if "_env_file" not in values:
            values["_env_file"] = _lang3s_env_file()
        super().__init__(**values)

    @field_validator("analytics_duckdb_memory_limit")
    @classmethod
    def _check_duckdb_memory_limit(cls, value: str) -> str:
        """Accept only a positive number followed by a DuckDB memory unit; the value is stored as given."""
        match = _DUCKDB_MEMORY_LIMIT.fullmatch(value)
        if match is None or float(match.group(1)) <= 0:
            raise ValueError(
                "analytics_duckdb_memory_limit must be a positive number followed by one of "
                "B, KB, MB, GB, TB, KiB, MiB, GiB, TiB (for example 1GB)"
            )
        return value

    @field_validator(
        "annotation_queue_name",
        "topic_model_queue_name",
        "analytics_update_queue_name",
        "events_channel",
        "ontology_update_channel",
        "topic_model_finished_channel",
        "ner_model",
        "agent_model",
        "lora_agent_base_model",
    )
    @classmethod
    def _check_non_blank_strings(cls, value: str, info: ValidationInfo) -> str:
        """Reject empty or whitespace-only identifiers and names."""
        if not value.strip():
            raise ValueError(f"{info.field_name} must not be empty or blank")
        return value

    @field_validator("redis_host")
    @classmethod
    def _check_redis_host(cls, value: str) -> str:
        """Reject empty Redis hostnames or hostnames containing whitespace."""
        if not value or any(ch.isspace() for ch in value):
            raise ValueError("redis_host must be a non-empty hostname or IP address without whitespace")
        return value

    @field_validator("auth_url")
    @classmethod
    def _check_auth_url(cls, value: str) -> str:
        """Validate that auth_url is an HTTP(S) URL without a trailing slash."""
        return _validate_http_url(value, "auth_url", allow_trailing_slash=False)

    @field_validator("jwt_issuer")
    @classmethod
    def _default_jwt_issuer(cls, value: str, info: ValidationInfo) -> str:
        """Fall back to auth_url when empty. A set value is kept exactly, as tokens must match it exactly."""
        return value or info.data.get("auth_url", "")

    @field_validator("lora_agent_base_url")
    @classmethod
    def _check_lora_agent_base_url(cls, value: str) -> str:
        """Validate that lora_agent_base_url is an HTTP(S) URL."""
        return _validate_http_url(value, "lora_agent_base_url", allow_trailing_slash=True)

    @field_validator("agent_base_url")
    @classmethod
    def _check_agent_base_url(cls, value: str | None) -> str | None:
        """Normalize empty strings to None and validate non-empty agent_base_url values."""
        if value is None or value == "":
            return None
        return _validate_http_url(value, "agent_base_url", allow_trailing_slash=True)

    @field_validator("cors_allowed_origins")
    @classmethod
    def _check_cors_allowed_origins(cls, value: list[str] | None) -> list[str] | None:
        """Validate that each configured CORS origin is '*' or a clean HTTP(S) origin."""
        if value is None:
            return None
        for origin in value:
            if origin == "*":
                continue
            _validate_http_url(origin, "cors_allowed_origins", allow_trailing_slash=False)
            parsed = urlsplit(origin)
            if (
                parsed.path
                or parsed.query
                or parsed.fragment
                or parsed.username is not None
                or parsed.password is not None
            ):
                raise ValueError("cors_allowed_origins entries must be origins without path, query, fragment, or creds")
        return value

    @field_validator("system_key", "database_url")
    @classmethod
    def _check_not_placeholder_secret(cls, value: SecretStr | None, info: ValidationInfo) -> SecretStr | None:
        """Reject known placeholder secret prefixes."""
        if value is not None and value.get_secret_value().startswith(_PLACEHOLDER_PREFIXES):
            env_name = (info.field_name or "secret").upper()
            raise ValueError(f"{env_name} contains a placeholder secret value")
        return value

    ####################################################################################
    # Service settings
    ####################################################################################
    main_api_port: int = Field(default=23000, ge=1, le=65535, validation_alias="MAIN_API_PORT")
    """Port number for the main FastAPI service to listen on (1-65535)."""

    cors_allowed_origins: list[str] | None = Field(default=None, validation_alias="CORS_ALLOWED_ORIGINS")
    """List of allowed origins for CORS requests; if None, defaults to http://localhost:5173 for local development."""

    ####################################################################################
    # Authentication and security settings
    ####################################################################################
    # System API key, loaded by default from Docker secret /run/secrets/SYSTEM_KEY if present, else empty.
    system_key: SecretStr = Field(
        default_factory=lambda: SecretStr(_file_secret("SYSTEM_KEY")),
        validate_default=True,
        validation_alias="SYSTEM_KEY",
    )
    """System API key sent to the frontend /api/verify endpoint, masked as a SecretStr."""

    auth_url: str = Field(default="http://lang3s_frontend:3000", validation_alias="AUTH_URL")
    """Base URL of the frontend auth service (without trailing slash) used for JWKS and API key verification."""

    jwt_issuer: str = Field(default="", validate_default=True, validation_alias="JWT_ISSUER")
    """Issuer and audience every JWT must carry; must equal the frontend's ``JWT_ISSUER``. Defaults to ``auth_url``."""

    @computed_field
    @property
    def jwks_url(self) -> str:
        """JWKS endpoint URL derived from ``auth_url``."""
        return f"{self.auth_url}/api/auth/jwks"

    ####################################################################################
    # Database connection settings
    ####################################################################################
    database_url: SecretStr | None = Field(
        default_factory=lambda: _optional_file_secret("DATABASE_URL"),
        validate_default=True,
        validation_alias="DATABASE_URL",
    )
    """Database connection URL (credentials included), from the DATABASE_URL environment variable, the
    LANG3S_ENV_FILE dotenv file, or the Docker secret /run/secrets/DATABASE_URL, in that order. There is
    no default, so that no credentials live in code. Read it with ``require_database_url()``."""

    def require_database_url(self) -> str:
        """Return the database URL, or fail with a clear message when it isn't configured.

        Raises:
            ConfigValidationError: If neither DATABASE_URL nor its Docker secret is set.
        """
        if self.database_url is None:
            raise ConfigValidationError(
                "DATABASE_URL is not set. Set the environment variable or mount the "
                "/run/secrets/DATABASE_URL Docker secret."
            )
        return self.database_url.get_secret_value()

    ####################################################################################
    # Redis connection, queue, and pub/sub settings
    ####################################################################################
    redis_host: str = Field(default="localhost", validation_alias="REDIS_HOST")
    """Hostname or IP address of the Redis server used for queueing, caching, and pub/sub."""

    annotation_queue_name: str = Field(default="annotation_queue", validation_alias="ANNOTATION_QUEUE_NAME")
    """Name of the Redis queue used for text annotation tasks."""

    topic_model_queue_name: str = Field(default="topic_model_queue", validation_alias="TOPIC_MODEL_QUEUE_NAME")
    """Name of the Redis queue used for topic modeling tasks."""

    analytics_update_queue_name: str = Field(
        default="analytics_update_queue", validation_alias="ANALYTICS_UPDATE_QUEUE_NAME"
    )
    """Name of the Redis queue used for analytics update tasks."""

    events_channel: str = Field(default="lang3s-events", validation_alias="EVENTS_CHANNEL")
    """Name of the Redis pub/sub channel used to publish application events."""

    ontology_update_channel: str = Field(default="ontology_update", validation_alias="ONTOLOGY_UPDATE_CHANNEL")
    """Name of the Redis pub/sub channel used to broadcast ontology refresh notifications."""

    topic_model_finished_channel: str = Field(
        default="topic_model_finished", validation_alias="TOPIC_MODEL_FINISHED_CHANNEL"
    )
    """Name of the Redis pub/sub channel used to signal completion of topic modeling tasks."""

    ####################################################################################
    # Analytics settings
    ####################################################################################
    analytics_duckdb_threads: int = Field(default=2, gt=0, validation_alias="ANALYTICS_DUCKDB_THREADS")
    """Number of threads each analytics DuckDB connection may use. Must be positive."""

    analytics_duckdb_memory_limit: str = Field(default="1GB", validation_alias="ANALYTICS_DUCKDB_MEMORY_LIMIT")
    """Memory limit for each analytics DuckDB connection: a positive number followed by a DuckDB unit
    (``B, KB, MB, GB, TB, KiB, MiB, GiB, TiB``), for example ``1GB`` or ``512MiB``."""

    analytics_max_concurrent_queries: int = Field(default=4, gt=0, validation_alias="ANALYTICS_MAX_CONCURRENT_QUERIES")
    """Maximum number of analytics queries that run at the same time in one API process. Must be positive."""

    analytics_rebuild_batch_size: int = Field(default=500, gt=0, validation_alias="ANALYTICS_REBUILD_BATCH_SIZE")
    """Most documents an analytics rebuild reads from Postgres and writes to one Parquet file per batch. Must be
    positive."""

    kb_rebuild_batch_size: int = Field(default=100, gt=0, validation_alias="KB_REBUILD_BATCH_SIZE")
    """Most documents a Knowledge Base resolution or rebuild batch processes at once. Must be positive."""

    ####################################################################################
    # Annotation settings
    ####################################################################################
    annotation_num_workers: int = Field(default=1, gt=0, validation_alias="ANNOTATION_NUM_WORKERS")
    """Number of annotation worker processes, unless ``--num-workers`` is given. Must be positive."""

    annotation_job_idle_timeout: float = Field(
        default=1800.0, gt=0, allow_inf_nan=False, validation_alias="ANNOTATION_JOB_IDLE_TIMEOUT"
    )
    """Seconds an active annotation job may go without a batch before the worker marks it failed."""

    annotate_upload_max_bytes: int = Field(
        default=100 * 1024 * 1024, gt=0, validation_alias="ANNOTATE_UPLOAD_MAX_BYTES"
    )
    """Most bytes, summed over all files, one ``POST /job/annotate/upload`` request may upload. Must be positive."""

    ####################################################################################
    # Document ingestion and parser settings
    ####################################################################################
    fallback_unknown_text_mime_to_plain: bool = Field(
        default=True,
        validation_alias="FALLBACK_UNKNOWN_TEXT_MIME_TO_PLAIN",
    )
    """When True, unrecognized text/* MIME types fall back to the plain text parser;
    when False, they are rejected/skipped."""

    ####################################################################################
    # Keyword extraction settings
    ####################################################################################
    keyword_extraction_keyword_count: int = Field(default=5, gt=0, validation_alias="KEYWORD_EXTRACTION_KEYWORD_COUNT")
    """Number of keywords to extract from a document during keyword extraction."""

    keyword_extraction_diversity: float = Field(
        default=0.5, ge=0.0, le=1.0, allow_inf_nan=False, validation_alias="KEYWORD_EXTRACTION_DIVERSITY"
    )
    """Diversity parameter for keyword extraction; 0.0 (minimal diversity) to 1.0 (max diversity)."""

    ####################################################################################
    # Heavy tagger model settings
    ####################################################################################
    tagger_inference_device: Literal["cpu", "cuda", "mps"] = Field(
        default="cpu",
        validation_alias="TAGGER_INFERENCE_DEVICE",
    )
    """Hardware acceleration device to use for heavy tagging inference ('cpu', 'cuda', or 'mps')."""

    tagger_inference_batch_size: int = Field(default=8, gt=0, validation_alias="TAGGER_INFERENCE_BATCH_SIZE")
    """Maximum number of sentences to process in a single inference batch for the heavy tagger."""

    ####################################################################################
    # Embedding model settings
    ####################################################################################
    embedder_inference_device: Literal["cpu", "cuda", "mps"] = Field(
        default="cpu",
        validation_alias="EMBEDDER_INFERENCE_DEVICE",
    )
    """Hardware acceleration device to use for embedding inference ('cpu', 'cuda', or 'mps')."""

    embedder_inference_batch_size: int = Field(default=8, gt=0, validation_alias="EMBEDDER_INFERENCE_BATCH_SIZE")
    """Maximum number of chunks to process in a single inference batch for the embedder."""

    # Vector dimensions
    semantic_embedding_dimension: int = Field(
        default=384, ge=0, lt=2000, validation_alias="SEMANTIC_EMBEDDING_DIMENSION"
    )
    """Dimension of the semantic embedding vectors used for document similarity and retrieval."""

    token_embedding_dimension: int = Field(default=768, gt=0, validation_alias="TOKEN_EMBEDDING_DIMENSION")
    """Dimension of the token embedding vectors used for NER and other token-level tasks."""

    ####################################################################################
    # NER model settings
    ####################################################################################
    ner_model: str = Field(default="knowledgator/gliner-bi-base-v2.0", validation_alias="NER_MODEL")
    """Pretrained Hugging Face model identifier or local path for NER inference."""

    ner_confidence_threshold: float = Field(
        default=0.3, ge=0.0, le=1.0, allow_inf_nan=False, validation_alias="NER_CONFIDENCE_THRESHOLD"
    )
    """Confidence threshold [0.0, 1.0] for named entity recognition (NER) predictions."""

    ner_inference_device: Literal["cpu", "cuda", "mps"] = Field(default="cpu", validation_alias="NER_INFERENCE_DEVICE")
    """Hardware acceleration device to use for NER inference ('cpu', 'cuda', or 'mps')."""

    ####################################################################################
    # Topic modeling settings
    ####################################################################################
    topic_model_batch_size: int = Field(default=100, gt=0, validation_alias="TOPIC_MODEL_BATCH_SIZE")
    """Number of documents to accumulate before performing a partial fit on the topic model."""

    topic_model_reduced_dimension: int = Field(default=200, gt=0, validation_alias="TOPIC_MODEL_REDUCED_DIMENSION")
    """Reduced dimension for topic modeling after applying dimensionality reduction (e.g., PCA)."""

    topic_model_similarity_threshold: float = Field(
        default=0.45, ge=0.0, le=1.0, allow_inf_nan=False, validation_alias="TOPIC_MODEL_SIMILARITY_THRESHOLD"
    )
    """Similarity threshold [0.0, 1.0] for merging sentences into existing topics during topic modeling."""

    topic_model_fixed_similarity_threshold: float = Field(
        default=0.6,
        ge=0.0,
        le=1.0,
        allow_inf_nan=False,
        validation_alias="TOPIC_MODEL_FIXED_SIMILARITY_THRESHOLD",
    )
    """Similarity threshold [0.0, 1.0] for merging sentences into fixed topics during topic modeling."""

    topic_model_merge_similarity_threshold: float = Field(
        default=0.65,
        ge=0.0,
        le=1.0,
        allow_inf_nan=False,
        validation_alias="TOPIC_MODEL_MERGE_SIMILARITY_THRESHOLD",
    )
    """Similarity threshold [0.0, 1.0] for merging topics during topic model maintenance."""

    topic_model_merge_fixed_similarity_threshold: float = Field(
        default=0.75,
        ge=0.0,
        le=1.0,
        allow_inf_nan=False,
        validation_alias="TOPIC_MODEL_MERGE_FIXED_SIMILARITY_THRESHOLD",
    )
    """Similarity threshold [0.0, 1.0] for merging fixed topics during topic model maintenance."""

    topic_model_min_support: int = Field(default=10, gt=0, validation_alias="TOPIC_MODEL_MIN_SUPPORT")
    """Minimum number of sentences required for a topic to be considered valid and retained."""

    topic_model_min_document_count: int = Field(default=4, gt=0, validation_alias="TOPIC_MODEL_MIN_DOCUMENT_COUNT")
    """Minimum number of unique documents required for a topic to be considered valid and retained."""

    topic_model_merge_frequency: int = Field(default=400, gt=0, validation_alias="TOPIC_MODEL_MERGE_FREQUENCY")
    """Number of documents to process before performing a topic merge operation."""

    topic_model_finalize_timeout: float = Field(
        default=3000.0, gt=0, allow_inf_nan=False, validation_alias="TOPIC_MODEL_FINALIZE_TIMEOUT"
    )
    """Maximum seconds to wait for topic model finalization pub/sub confirmation."""

    ####################################################################################
    # Search settings
    ####################################################################################
    search_min_similarity: float = Field(
        default=0.35, ge=0.0, le=1.0, allow_inf_nan=False, validation_alias="SEARCH_MIN_SIMILARITY"
    )
    """Similarity threshold [0.0, 1.0] below which a search by meaning leaves out a sentence."""

    ####################################################################################
    # Training settings
    ####################################################################################
    training_device: Literal["cpu", "cuda", "mps"] = Field(default="cpu", validation_alias="TRAINING_DEVICE")
    """Hardware acceleration device to use for model training ('cpu', 'cuda', or 'mps')."""

    ####################################################################################
    # Agent settings
    ####################################################################################
    agent_model: str = Field(default="google/gemma-4-E2B-it", validation_alias="AGENT_MODEL")
    """Name of agent model to use for reasoning and decision-making tasks."""

    agent_base_url: str | None = Field(default=None, validation_alias="AGENT_BASE_URL")
    """Base URL of the OpenAI-compatible agent model provider. Topic naming uses the LLM only when it is set."""

    agent_model_context_window: int = Field(default=9186, gt=0, validation_alias="AGENT_MODEL_CONTEXT_WINDOW")
    """Context window size for the agent model."""

    # Agent API key, loaded by default from Docker secret /run/secrets/AGENT_API_KEY if present, else empty.
    agent_api_key: SecretStr = Field(
        default_factory=lambda: SecretStr(_file_secret("AGENT_API_KEY")),
        validate_default=True,
        validation_alias="AGENT_API_KEY",
    )
    """API key for the agent model provider, masked as a SecretStr. Empty when the provider needs no key."""

    ####################################################################################
    # Local LoRA agent settings
    ####################################################################################
    lora_agent_base_url: str = Field(default="http://localhost:8000", validation_alias="LORA_AGENT_BASE_URL")
    """Base URL for the local LoRA agent model server."""

    lora_agent_base_model: str = Field(default="qwen-2.5-1.5b", validation_alias="LORA_AGENT_BASE_MODEL")
    """Name of the base model for the local LoRA agent, used for reasoning and decision-making tasks."""

    ####################################################################################
    # Storage path settings
    ####################################################################################
    root_dir: Path = Field(default_factory=lambda: Path.cwd() / "filestore", validation_alias="ROOT_DIR")
    """Root storage directory for files, artifacts, and persisted model checkpoints. Read from ROOT_DIR;
    defaults to ``<cwd>/filestore``, computed each time ``Config()`` is created."""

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

    @computed_field
    @property
    def analytics_data_dir(self) -> Path:
        """Root directory for analytics files, resolving to ``<root_dir>/analytics``. Per-batch Parquet files are
        staged under ``_staging/job_id=N/`` and published to ``<gen>/annotations/job-N/`` (the generation named in
        ``CURRENT``) when the job completes."""
        return self.root_dir / "analytics"


config = Config()
