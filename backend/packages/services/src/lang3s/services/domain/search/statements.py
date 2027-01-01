"""SQL that the searches for sentences and for documents share."""

import re
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from pgvector import HalfVector
from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import (
    CTE,
    ColumnElement,
    Float,
    Integer,
    Select,
    String,
    Subquery,
    Text,
    cast,
    column,
    func,
    literal,
    select,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased

from lang3s.core import config, get_logger
from lang3s.services.common.exceptions import ServiceUnavailableException
from lang3s.services.common.text_models import TextAnnotationModel

from .schemas import TextRange

type Embedding = list[float] | HalfVector

logger = get_logger(__name__)

_CONTENT_INDEX = "idx_text_annotations_content_fts"
RRF_K = 60
"""The constant of reciprocal rank fusion, which keeps the first ranks from outweighing all others."""
_STATEMENT_TIMEOUT = "10s"
_QUERY_CANCELED = "57014"
# Starts of the Unicode names of letters in scripts that the keyword index splits into pairs or single characters.
_PAIRED_SCRIPTS = (
    "CJK",
    "IDEOGRAPHIC",
    "HIRAGANA",
    "KATAKANA",
    "HALFWIDTH KATAKANA",
    "HANGUL",
    "HALFWIDTH HANGUL",
    "KHMER",
    "MYANMAR",
)


def fuse(keyword: Select[*tuple[Any, ...]], semantic: Select[*tuple[Any, ...]]) -> Select[*tuple[Any, ...]]:
    """Merge two selects of (``id``, ``score``) with reciprocal rank fusion.

    Returns a select of each id once, with ``id``, ``score``, ``keyword_match`` and ``semantic_match``. Further columns,
    which both selects must have with the same value for an id, are kept.
    """
    by_keyword, by_meaning = _ranked(keyword, "keyword"), _ranked(semantic, "semantic")
    return select(
        *(
            func.coalesce(by_keyword.c[name], by_meaning.c[name]).label(name)
            for name in by_keyword.c.keys()
            if name != "rrf"
        ),
        (func.coalesce(by_keyword.c.rrf, 0.0) + func.coalesce(by_meaning.c.rrf, 0.0)).label("score"),
        by_keyword.c.id.is_not(None).label("keyword_match"),
        by_meaning.c.id.is_not(None).label("semantic_match"),
    ).select_from(by_keyword.join(by_meaning, by_keyword.c.id == by_meaning.c.id, full=True))


def _ranked(hits: Select[*tuple[Any, ...]], name: str) -> Subquery:
    scored = hits.subquery()
    rank = func.row_number().over(order_by=(scored.c.score.desc(), scored.c.id))
    kept = [column for column in scored.c if column.name != "score"]
    return select(*kept, (1.0 / cast(RRF_K + rank, Float)).label("rrf")).subquery(name)


def is_searchable_sentence() -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    """The conditions for an annotation that searches can find."""
    # The type is part of the SQL, because Postgres cannot match a bound value to the condition of a partial index.
    return (
        TextAnnotationModel.type_ == literal("sentence", String, literal_execute=True),
        TextAnnotationModel.is_stopword.is_(False),
    )


def search_took_too_long() -> ServiceUnavailableException:
    """Return the error for a search that exceeds a time limit."""
    return ServiceUnavailableException("The search took too long. Try a simpler query")


@contextmanager
def timeout_as_unavailable() -> Iterator[None]:
    """Turn the error of a statement that Postgres cancelled at the time limit into a 503."""
    try:
        yield
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) != _QUERY_CANCELED:
            raise
        # The error is neither logged nor chained, because it contains the search query.
        logger.warning("A search was cancelled after %s", _STATEMENT_TIMEOUT)
        raise search_took_too_long() from None


def _splits_word(text: str, index: int) -> bool:
    """Whether ``index`` is inside a run of letters or of digits, which the keyword index keeps whole.

    Scripts that it splits into pairs or single characters, like Japanese and Korean, have no such runs.
    """
    if not 0 < index < len(text):
        return False
    before, after = text[index - 1], text[index]
    return (before.isdigit() and after.isdigit()) or (_is_unpaired_letter(before) and _is_unpaired_letter(after))


def _is_unpaired_letter(char: str) -> bool:
    # Combining marks (M) belong to the letter before them.
    return unicodedata.category(char)[0] in "LM" and not unicodedata.name(char, "").startswith(_PAIRED_SCRIPTS)


def keyword_ranges(text: str, terms: tuple[str, ...], positions: list[list[int]]) -> list[TextRange]:
    """Return the sorted ranges of ``terms`` in ``text``, with overlapping ones merged.

    ``positions`` are the [offset, length] pairs from PGroonga. It never finds a term that contains whitespace, so
    phrases are matched here as the keyword query matches them: in any case, with any or no whitespace between words.
    Both ways also find a term inside a longer word. The index does not, so those ranges are left out.
    """
    spans = [(start, start + length) for start, length in positions]
    for words in map(str.split, terms):
        if len(words) > 1:
            phrase = r"\s*".join(map(re.escape, words))
            spans += [match.span() for match in re.finditer(phrase, text, re.IGNORECASE)]

    ranges: list[TextRange] = []
    for start, end in sorted(spans):
        if _splits_word(text, start) or _splits_word(text, end):
            continue
        if ranges and start < ranges[-1].end:
            ranges[-1].end = max(ranges[-1].end, end)
        else:
            ranges.append(TextRange(start=start, end=end))
    return ranges


async def configure_search(session: AsyncSession, *, uses_keyword_index: bool, nearest: int | None) -> None:
    """Set the time limit and what the planner needs, for this transaction only.

    ``nearest`` is the largest number of nearest neighbours to look for, or None if there is no such search.
    """
    # These statements scan many partitions. Compiling them takes longer than running them, and much memory.
    settings = {"statement_timeout": _STATEMENT_TIMEOUT, "jit": "off"}
    if uses_keyword_index:
        settings["enable_seqscan"] = "off"
    if nearest is not None:
        settings |= {"hnsw.ef_search": str(nearest), "hnsw.iterative_scan": "strict_order"}
    # True limits the settings to this transaction.
    await session.execute(select(*(func.set_config(name, value, True) for name, value in settings.items())))


async def allow_sequential_scans(session: AsyncSession) -> None:
    """Undo what ``configure_search`` sets for the keyword index, for the rest of this transaction."""
    await session.execute(select(func.set_config("enable_seqscan", "on", True)))


def keyword_statement(pgroonga: str, *columns: InstrumentedAttribute[Any]) -> Select[*tuple[Any, ...]]:
    """Select the ``id``, ``columns`` and TF-IDF ``score`` of every sentence that matches a PGroonga query.

    PGroonga can apply this condition only in an index scan, so sequential scans must be off.
    """
    condition = func.pgroonga_condition(
        cast(pgroonga, Text),
        column("scorers").op("=>")(cast(["scorer_tf_idf($index)"], ARRAY(Text))),
        column("index_name").op("=>")(cast(_CONTENT_INDEX, Text)),
    )
    return select(
        TextAnnotationModel.id,
        *columns,
        func.pgroonga_score(column("tableoid"), column("ctid"), type_=Float).label("score"),
    ).where(*is_searchable_sentence(), TextAnnotationModel.content.bool_op("&@~")(condition))


def nearest_statement(
    columns: Sequence[InstrumentedAttribute[Any]],
    embedding_column: InstrumentedAttribute[Any],
    embedding: Embedding,
    *conditions: ColumnElement[bool],
    limit: int,
    min_similarity: float,
) -> Select[*tuple[Any, ...]]:
    """Select ``columns`` and the cosine similarity (``score``) of the ``limit`` rows nearest to ``embedding``."""
    vector = cast(embedding, HALFVEC(config.semantic_embedding_dimension))
    distance = embedding_column.cosine_distance(vector).label("distance")
    # The index gives the nearest rows only for this exact order and limit, so the minimum is applied outside.
    nearest = select(*columns, distance).where(*conditions).order_by(distance).limit(limit).subquery("nearest")
    # Compares the distance and not the similarity: Postgres sorts NaN above every number.
    return select(
        *(nearest.c[each.key] for each in columns),
        (1.0 - nearest.c.distance).label("score"),
    ).where(nearest.c.distance <= 1.0 - min_similarity)


def nearest_sentences(
    columns: Sequence[InstrumentedAttribute[Any]],
    embedding: Embedding,
    *conditions: ColumnElement[bool],
    excluded: str | None = None,
    limit: int,
    min_similarity: float,
) -> Select[*tuple[Any, ...]]:
    """Like ``nearest_statement``, for the searchable sentences that do not match the PGroonga query ``excluded``.

    With ``excluded``, sequential scans must be off.
    """
    if excluded is not None:
        conditions += (TextAnnotationModel.id.not_in(select(_excluded_annotations(excluded).c.id)),)
    return nearest_statement(
        columns,
        TextAnnotationModel.embedding,
        embedding,
        *is_searchable_sentence(),
        *conditions,
        limit=limit,
        min_similarity=min_similarity,
    )


def _excluded_annotations(pgroonga: str) -> CTE:
    """Select the ``id`` of every annotation that matches a PGroonga query. Sequential scans must be off."""
    # Outside a scan of the keyword index, PGroonga matches by other rules: "art" would exclude "party". The lookup has
    # no other condition, so that Postgres cannot choose another index for it. It is materialized, because Postgres
    # would otherwise repeat it for every partition.
    annotation = aliased(TextAnnotationModel)
    return (
        select(annotation.id)
        .where(annotation.content.bool_op("&@~")(cast(pgroonga, Text)))
        .cte()
        .prefix_with("MATERIALIZED")
    )


def match_positions(terms: Sequence[str]) -> ColumnElement[Any]:
    """The [offset, length] of each of ``terms`` in the content of an annotation, for ``keyword_ranges``."""
    return func.pgroonga_match_positions_character(
        TextAnnotationModel.content, cast(list(terms), ARRAY(Text)), type_=ARRAY(Integer, dimensions=2)
    )
