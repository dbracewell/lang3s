"""Central logging configuration and security sanitization for Lang3s.

Configures a unified stdout stream handler with optional Uvicorn-style color formatting,
installs credential-redaction filters to prevent sensitive query tokens and Postgres URL
passwords from leaking into logs, and silences verbose logging and progress bars from
third-party libraries (Hugging Face, Transformers, GLiNER, httpx, Uvicorn access logs).
"""

import importlib.util
import logging
import logging.config
import os
import re
import warnings
from logging import Logger
from logging.config import dictConfig


class RedactTransportTokens(logging.Filter):
    """Logging filter to redact credentials from log records.

    Inspects message text and arguments for query tokens like `?token=...` or
    `&access_token=...` and for passwords in `postgresql://user:password@host` or
    `postgresql+driver://user:password@host` URLs, and replaces the secret values with `[redacted]`.
    Formatted tracebacks (``exc_info``) and stack info are redacted the same way.
    """

    # Regex targeting sensitive query parameters such as token=... or access_token=...
    _token = re.compile(r'([?&](?:token|access_token)=)[^\s&"#]+', re.IGNORECASE)
    # Regex targeting the password in postgresql:// and postgresql+<driver>:// URLs (user:password@host).
    # The password runs to the last ``@`` of the authority and never crosses ``/``, ``?``, ``#``, whitespace or
    # quotes, so a passwordless ``host:port`` followed later by an ``@`` is left alone.
    _postgres_password = re.compile(
        r"""(\bpostgresql(?:\+\w+)?://[^:/@\s]*:)[^/?#\s'"]+(?=@)""", re.IGNORECASE
    )
    # Stateless formatter reused to render tracebacks before they are redacted.
    _exc_formatter = logging.Formatter()

    @classmethod
    def redact(cls, value: object) -> object:
        """Replace ``token=``/``access_token=`` values and Postgres URL passwords with ``[redacted]``.

        Args:
            value: The object to inspect. If a string, query tokens and the password of every
                ``postgresql://`` or ``postgresql+driver://`` URL are masked. URLs without a password are
                left unchanged. Non-string values are returned unchanged.

        Returns:
            The sanitized string or original non-string object.
        """
        if not isinstance(value, str):
            return value
        value = cls._token.sub(r"\1[redacted]", value)
        return cls._postgres_password.sub(r"\1[redacted]", value)

    @classmethod
    def _redact_arg(cls, value: object) -> object:
        """Redact ``value``, first turning an exception into its ``str()`` so its message is sanitized too."""
        if isinstance(value, BaseException):
            return cls.redact(str(value))
        return cls.redact(value)

    def filter(self, record: logging.LogRecord) -> bool:
        """Sanitize credential tokens and Postgres URL passwords in record message and arguments before emission.

        Exceptions in the message or arguments are replaced by their redacted ``str()``. Other non-string values
        are kept as they are so numeric formatting such as ``%d`` still works. When the record carries
        ``exc_info``, its traceback is formatted once and the redacted text is cached in ``exc_text``, which
        ``Formatter.format`` uses instead of formatting the traceback again. ``stack_info`` is redacted too.

        Limitation: because ``exc_text`` is pre-filled, a formatter that overrides ``formatException`` is
        bypassed, and handlers that read ``record.exc_info`` directly (for example structured JSON or
        error-tracking handlers) still see the unredacted exception object.

        Args:
            record: The LogRecord instance about to be logged.

        Returns:
            True, indicating the record should be processed and emitted.
        """
        record.msg = self._redact_arg(record.msg)
        if isinstance(record.args, tuple):
            # Preserve the tuple structure commonly expected by standard formatting
            record.args = tuple(self._redact_arg(value) for value in record.args)
        elif isinstance(record.args, dict):
            record.args = {key: self._redact_arg(value) for key, value in record.args.items()}
        if record.exc_info and not record.exc_text:
            record.exc_text = self._exc_formatter.formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = str(self.redact(record.exc_text))
        if isinstance(record.stack_info, str):
            record.stack_info = str(self.redact(record.stack_info))
        return True


# Track initialization state so dictConfig is only executed once
_is_initialized = False

# Suppress progress bars and noisy warnings across common ML and HTTP libraries
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
os.environ["TQDM_DISABLE"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"
os.environ["TRANSFORMERS_VERBOSITY"] = "error"
warnings.filterwarnings("ignore")

_root_logger: Logger | None = None

# Use Uvicorn's color-coded formatter if Uvicorn is present; otherwise fallback to standard logging
if importlib.util.find_spec("uvicorn") is not None:
    DEFAULT_FORMATTER = {
        "()": "uvicorn.logging.DefaultFormatter",
        "fmt": "%(levelprefix)s %(asctime)s | %(name)s | %(message)s",
        "datefmt": "%Y-%m-%d %H:%M:%S",
        "use_colors": False,
    }
else:
    DEFAULT_FORMATTER = {
        "format": "%(levelname)s %(asctime)s | %(name)s | %(message)s",
        "datefmt": "%Y-%m-%d %H:%M:%S",
    }

# Logging configuration payload: all output streams to stdout, root logger at INFO,
# specific submodules configured individually.
LOGGING_CONFIG = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "redact_tokens": {
            "()": RedactTransportTokens,
        },
    },
    "formatters": {
        "default_formatter": DEFAULT_FORMATTER,
    },
    "handlers": {
        "stream": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stdout",
            "formatter": "default_formatter",
            "filters": ["redact_tokens"],
            "level": "DEBUG",
        },
    },
    "loggers": {
        "": {
            "handlers": ["stream"],
            "level": "INFO",
        },
    },
}


def __initialize_logging() -> None:
    """Apply LOGGING_CONFIG once, then adjust third-party log level thresholds.

    Sets 'lang3s' loggers to DEBUG, while suppressing chatter from uvicorn,
    httpx, fastcoref, transformers, gliner, and numexpr.
    """
    global _is_initialized
    global _root_logger
    if _is_initialized:
        return
    _is_initialized = True
    dictConfig(LOGGING_CONFIG)

    # Core project namespace defaults to DEBUG for rich traceability
    logging.getLogger("lang3s").setLevel(logging.DEBUG)

    # Restrict verbose third-party loggers to WARNING or ERROR
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("fastcoref.modeling").setLevel(logging.WARNING)
    logging.getLogger("transformers").setLevel(logging.ERROR)
    logging.getLogger("gliner").setLevel(logging.ERROR)
    logging.getLogger("numexpr.utils").setLevel(logging.ERROR)
    logging.getLogger("torch.distributed.elastic.multiprocessing.redirects").setLevel(logging.ERROR)
    logging.getLogger("httpx2").setLevel(logging.WARNING)


# Internal cache of instantiated logger instances mapped by name
__existing_loggers: dict[str, Logger] = {}


def get_logger(name: str) -> Logger:
    """Return a DEBUG-level logger under the given name, initializing logging on first use.

    Loggers are cached by name to ensure consistent handler attachments.

    Args:
        name: Logger name; typically ``__name__`` of the calling module or a
            hierarchical dotted namespace such as ``"lang3s.agents"``.

    Returns:
        The cached Logger instance configured for the specified name.
    """
    __initialize_logging()
    logger = __existing_loggers.get(name, None)
    if logger:
        return logger

    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)
    __existing_loggers[name] = logger

    return logger


# Module-level convenience logger for general framework components
DEFAULT_LOGGER: Logger = get_logger("lang3s")
