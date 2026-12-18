"""Span embeddings derived from the embeddings of the tokens a span covers."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from .text import TextAnnotation


def mean_token_embedding(tokens: Iterable[TextAnnotation]) -> np.ndarray | None:
    """Return the plain (unnormalized) mean of the tokens' embeddings, or None when no token has an embedding.

    Tokens whose embedding is None are skipped. The result keeps the dtype of the token embeddings.

    Args:
        tokens: The token annotations a span covers.

    Returns:
        The mean embedding vector, or None if no token carries an embedding.
    """
    embeddings = [token.embedding for token in tokens if token.embedding is not None]
    if not embeddings:
        return None
    return np.mean(embeddings, axis=0)
