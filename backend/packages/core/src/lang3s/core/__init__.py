"""Core shared library for the Lang3s framework.

Provides foundational infrastructure used across all Lang3s packages, including:
- Runtime configuration management via Pydantic settings.
- Centralized structured logging with credential redaction.
- Custom domain exceptions mapping to HTTP error codes.
- Text, URL, and document normalizers.
- Redis client wrappers for queues and pub/sub.
- Task execution and parallelism primitives (threading, multiprocessing, asyncio).
- File ingestion, MIME type detection, and structured text parsing.
"""

from .config import config
from .logger import DEFAULT_LOGGER, get_logger

__all__ = ["config", "DEFAULT_LOGGER", "get_logger"]
