"""Lang3s NLP package.

Provides linguistic annotation data models, ontology management, multilingual
language rules, embedding computation, spaCy integration, GLiNER NER, neural
and constituent coreference resolution, multitask sequence tagging, and event extraction.
"""

from lang3s.nlp.download import download_models

__all__ = ["download_models"]
