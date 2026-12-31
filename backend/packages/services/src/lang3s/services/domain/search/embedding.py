"""Embedding of search queries."""

import asyncio
from concurrent.futures import ThreadPoolExecutor

from lang3s.core import get_logger
from lang3s.services.common.exceptions import ServiceUnavailableException

logger = get_logger(__name__)

# One thread, so searches take turns on the model and do not fill up the event loop's default executor.
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="embed-query")


async def embed_query(text: str) -> list[float]:
    """Return the embedding of ``text`` without blocking the event loop. The first call loads the model.

    Raises:
        ServiceUnavailableException: If the model cannot be loaded or run. The next call tries again.
    """
    try:
        return await asyncio.get_running_loop().run_in_executor(_executor, _embed, text)
    except Exception as error:
        logger.exception("Could not embed a search query")
        raise ServiceUnavailableException("Search by meaning is temporarily unavailable") from error


def _embed(text: str) -> list[float]:
    # Imported here because it loads torch, which nothing else in the search modules needs.
    from lang3s.nlp.embedding import Embedder

    return [float(value) for value in Embedder()([text]).sentence_embeddings[0]]
