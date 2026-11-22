"""Lang3s NLP package.

Provides linguistic annotation data models, ontology management, multilingual
language rules, embedding computation, spaCy integration, GLiNER NER, neural
and constituent coreference resolution, multitask sequence tagging, and event extraction.
"""

from typing import TYPE_CHECKING

__all__ = ["download_models"]

if TYPE_CHECKING:
    from lang3s.nlp.download import download_models
else:

    def __getattr__(name: str) -> object:
        """Lazily import ``download_models`` so importing ``lang3s.nlp`` does not load the model libraries."""
        if name == "download_models":
            from lang3s.nlp.download import download_models

            globals()["download_models"] = download_models
            return download_models
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """List the public names, including lazily imported ones, without triggering their import."""
    return sorted(set(globals()) | set(__all__))
