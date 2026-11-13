"""Language-specific registries and factory lookups.

Provides `get_language(code)` to retrieve specialized language configurations
(e.g., `English`) with automatic fallback to `DefaultLanugage`.
"""

from .core import DefaultLanugage, Language  # noqa: E402
from .en import English  # noqa: E402

_language_instances: dict[str, Language] = {
    "en": English(),
}


def get_language(code: str) -> Language:
    """Retrieve the registered `Language` instance for a given ISO language code.

    Args:
        code: ISO-639 language code (e.g., 'en', 'es', 'zh').

    Returns:
        A specialized `Language` instance or `DefaultLanugage` if unspecialized.
    """
    return _language_instances.get(code, DefaultLanugage(code))


__all__ = [
    "Language",
    "DefaultLanugage",
    "English",
    "get_language",
]
