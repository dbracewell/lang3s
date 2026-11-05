from .core import DefaultLanugage, Language  # noqa: E402
from .en import English  # noqa: E402

_language_instances = {
    "en": English(),
}


def get_language(code: str) -> Language:
    return _language_instances.get(code, DefaultLanugage(code))
