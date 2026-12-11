from typing import TYPE_CHECKING

from ._constants import REDUCER_FILE_NAME

__all__ = ["REDUCER_FILE_NAME", "Lang3sTopicModel"]

if TYPE_CHECKING:
    from .model import Lang3sTopicModel
else:

    def __getattr__(name: str) -> object:
        """Lazily import ``Lang3sTopicModel`` so importing this package does not load the model libraries."""
        if name == "Lang3sTopicModel":
            from .model import Lang3sTopicModel

            globals()["Lang3sTopicModel"] = Lang3sTopicModel
            return Lang3sTopicModel
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """List the public names, including lazily imported ones, without triggering their import."""
    return sorted(set(globals()) | set(__all__))
