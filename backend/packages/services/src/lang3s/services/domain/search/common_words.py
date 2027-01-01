"""Find the words that are too common to search for by themselves."""

import time
from collections import defaultdict
from collections.abc import Collection

from sqlalchemy import Text, and_, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.core import get_logger
from lang3s.services.common.text_models import DocumentModel, TextAnnotationModel

from .query import quote_term
from .statements import is_searchable_sentence, search_took_too_long

logger = get_logger(__name__)

# A word is common if more than one in this many sentences of a language has it.
_COMMON_WORD_RATIO = 10
_MIN_LANGUAGE_SENTENCES = 1000
# No lookup of a common word starts later than this after the first one. Each one also has the statement timeout.
_MAX_LOOKUP_SECONDS = 10


async def find_common_words(session: AsyncSession, words: Collection[str]) -> set[str]:
    """Return those of ``words`` that occur in many of the sentences of any one language."""
    if not words:
        return set()
    is_searchable = and_(*is_searchable_sentence())
    # Documents without a language count as one more language.
    language_or_empty = func.coalesce(DocumentModel.metadata_json["language"].astext, "")
    documents = select(DocumentModel.id, language_or_empty.label("language")).subquery()
    languages = await session.execute(
        select(documents.c.language, func.count())
        .join(TextAnnotationModel, TextAnnotationModel.document_id == documents.c.id)
        .where(is_searchable)
        .group_by(documents.c.language)
        .having(func.count() >= _MIN_LANGUAGE_SENTENCES)
    )
    sentences = {language: count for language, count in languages.all()}
    if not sentences:
        return set()

    # The keyword index ignores case, so all spellings of a word share one lookup.
    spellings: defaultdict[str, set[str]] = defaultdict(set)
    for word in words:
        spellings[word.lower()].add(word)

    common: set[str] = set()
    started = time.monotonic()
    # One statement for each word: a single one for all words made Postgres run out of memory.
    for word in sorted(spellings):
        if time.monotonic() - started > _MAX_LOOKUP_SECONDS:
            logger.warning("A search was cancelled: its common word lookups took over %ss", _MAX_LOOKUP_SECONDS)
            raise search_took_too_long()
        # The lookup has no other condition, and its result is materialized, so that Postgres cannot choose another
        # index for it. Outside the keyword index, PGroonga matches by other rules.
        matches = (
            select(TextAnnotationModel.document_id, is_searchable.label("is_searchable"))
            .where(TextAnnotationModel.content.bool_op("&@~")(cast(quote_term(word), Text)))
            .cte()
            .prefix_with("MATERIALIZED")
        )
        counts = await session.execute(
            select(documents.c.language, func.count())
            .join(matches, matches.c.document_id == documents.c.id)
            .where(matches.c.is_searchable)
            .group_by(documents.c.language)
        )
        if any(
            language in sentences and count * _COMMON_WORD_RATIO > sentences[language]
            for language, count in counts.all()
        ):
            common |= spellings[word]
    return common
