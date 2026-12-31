"""Score keyword, semantic and hybrid search on a sample, and print the results."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from lang3s.core import config, get_logger
from lang3s.nlp.embedding import Embedder
from lang3s.services.common.db import async_database_url, sync_database_url
from lang3s.services.common.exceptions import ServiceUnavailableException
from lang3s.services.domain.search.query import SearchQuery, SearchQueryError, parse_query
from lang3s.services.domain.search.repository import SearchRepository
from lang3s.services.domain.search.schemas import SearchMode

from .database import TOKENIZERS, store_passages, temporary_database, use_tokenizer
from .errors import EvaluationError
from .metrics import kept_share, ndcg, rank_passages, recall
from .questions import short_question
from .sample import LANGUAGES, Question, Sample, load_sample
from .text import split_sentences

_CONCURRENT_SEARCHES = 8
_SENTENCES_PER_SEARCH = 1_000
_TEXTS_PER_BATCH = 512
_QUESTIONS_PER_CHUNK = 64
_MINIMUM_SIMILARITIES = [percent / 100 for percent in range(20, 71, 5)]

logger = get_logger(__name__)


@dataclass(frozen=True)
class _Form:
    """One form of all questions: as written, or short."""

    queries: list[SearchQuery | None]
    """None for a question that the API rejects."""

    embeddings: np.ndarray


@dataclass(frozen=True)
class _Setting:
    """A way to search. ``semantic`` has neither a choice of words nor a tokenizer."""

    mode: SearchMode
    words: str = "-"
    tokenizer: str = "-"


@dataclass(frozen=True)
class _Scores:
    ndcg: float
    recall: float
    failed: int


def score(sample_dir: Path, server_url: str) -> None:
    """Print the scores of every language of the sample. Each gets its own temporary database on the server.

    Raises:
        EvaluationError: If the sample, the embedding model or the temporary database cannot be used.
    """
    samples = {language: load_sample(sample_dir, language) for language in LANGUAGES}
    for language, sample in samples.items():
        _score_language(language, sample, server_url)


def _score_language(language: str, sample: Sample, server_url: str) -> None:
    sentences = [split_sentences(passage.text) for passage in sample.passages]
    logger.info("%s: embedding %d sentences", LANGUAGES[language], sum(map(len, sentences)))
    embeddings = _embed([sentence for contents in sentences for sentence in contents])
    texts = [question.text for question in sample.questions]
    forms = [_form(texts), _form([short_question(text, language) for text in texts])]

    with temporary_database(server_url) as url:
        engine = create_engine(sync_database_url(url))
        try:
            logger.info("%s: storing the sentences", LANGUAGES[language])
            with engine.begin() as conn:
                store_passages(conn, sample.passages, sentences, embeddings)
            scores = {_Setting("semantic"): _score_setting(url, _Setting("semantic"), forms, sample.questions)}
            for tokenizer in TOKENIZERS:
                with engine.begin() as conn:
                    use_tokenizer(conn, tokenizer)
                for mode in ("keyword", "hybrid"):
                    for words in ("all", "any"):
                        setting = _Setting(mode, words, tokenizer)
                        scores[setting] = _score_setting(url, setting, forms, sample.questions)
        finally:
            engine.dispose()

    print(
        f"\n{LANGUAGES[language]}: {len(sample.questions)} questions, {len(sample.passages)} passages, "
        f"{len(embeddings)} sentences\n"
    )
    _print_scores(scores)
    _print_kept_shares(sample, sentences, embeddings, forms)


def _embed(texts: list[str]) -> np.ndarray:
    """Return one row for each text. Texts of similar length share a batch, which saves padding."""
    embeddings = np.zeros((len(texts), config.semantic_embedding_dimension), dtype=np.float32)
    order = sorted(range(len(texts)), key=lambda n: len(texts[n]))
    try:
        embedder = Embedder()
        for start in range(0, len(order), _TEXTS_PER_BATCH):
            batch = order[start : start + _TEXTS_PER_BATCH]
            embeddings[batch] = embedder([texts[n] for n in batch]).sentence_embeddings
            if start // _TEXTS_PER_BATCH % 20 == 19:
                logger.info("Embedded %d of %d texts", start + len(batch), len(texts))
    except Exception as error:
        raise EvaluationError(f"The embedding model failed: {type(error).__name__}: {error}") from error
    return embeddings


def _form(texts: list[str]) -> _Form:
    queries = [_parse(text) for text in texts]
    embeddings = _embed([query.semantic_text if query else text for query, text in zip(queries, texts, strict=True)])
    return _Form(queries, embeddings)


def _parse(text: str) -> SearchQuery | None:
    try:
        return parse_query(text)
    except SearchQueryError:
        return None


def _match_any_word(query: SearchQuery) -> SearchQuery:
    # Terms never contain a quote, so each one can be quoted as it is.
    alternatives = " OR ".join(f'"{term}"' for term in query.highlight_terms)
    return replace(query, pgroonga=parse_query(alternatives).pgroonga)


def _score_setting(
    url: str, setting: _Setting, forms: Sequence[_Form], questions: Sequence[Question]
) -> tuple[_Scores, ...]:
    """Return the scores of each form of the questions. A question that fails scores 0."""
    logger.info("Searching: %s, words: %s, tokenizer: %s", setting.mode, setting.words, setting.tokenizer)
    results = []
    for form in forms:
        rankings = asyncio.run(_search_all(url, setting, form))
        found = [(ranking or [], question.relevant) for ranking, question in zip(rankings, questions, strict=True)]
        results.append(
            _Scores(
                ndcg=float(np.mean([ndcg(ranking, relevant, 10) for ranking, relevant in found])),
                recall=float(np.mean([recall(ranking, relevant, 100) for ranking, relevant in found])),
                failed=rankings.count(None),
            )
        )
    return tuple(results)


async def _search_all(url: str, setting: _Setting, form: _Form) -> list[list[str] | None]:
    """Return the ranked passages of each question, or None for one that the API rejects or that times out."""
    rankings: list[list[str] | None] = [None] * len(form.queries)
    # The workers take turns on this iterator.
    pending = iter(enumerate(form.queries))
    # Not shared between settings, because a connection may remember the keyword index that was replaced.
    engine = create_async_engine(async_database_url(url), pool_size=_CONCURRENT_SEARCHES)

    async def work() -> None:
        for n, query in pending:
            if query is not None:
                if setting.words == "any":
                    query = _match_any_word(query)
                embedding = None if setting.mode == "keyword" else form.embeddings[n].tolist()
                rankings[n] = await _search(AsyncSession(engine), query, setting.mode, embedding)

    try:
        async with asyncio.TaskGroup() as group:
            for _ in range(_CONCURRENT_SEARCHES):
                group.create_task(work())
    except ExceptionGroup as errors:
        raise errors.exceptions[0] from None
    finally:
        await engine.dispose()
    return rankings


async def _search(
    session: AsyncSession, query: SearchQuery, mode: SearchMode, embedding: list[float] | None
) -> list[str] | None:
    # Closing the session ends the transaction, and with it the settings of the search.
    async with session:
        try:
            items, _ = await SearchRepository(session).search_sentences(
                query, mode, embedding, config.search_min_similarity, offset=0, limit=_SENTENCES_PER_SEARCH
            )
        except ServiceUnavailableException:
            return None
    return rank_passages(item.document_id for item in items)


def _print_scores(scores: dict[_Setting, tuple[_Scores, ...]]) -> None:
    columns = f"{'nDCG@10':>9}{'recall@100':>12}"
    print(f"{'':50}{'as written':>21}{'short':>21}{'difference':>21}{'failed':>16}")
    print(f"{'mode':10}{'words':7}{'tokenizer':33}{columns * 3}{'written':>9}{'short':>7}")
    for setting, (written, short) in scores.items():
        print(
            f"{setting.mode:10}{setting.words:7}{setting.tokenizer:33}"
            f"{written.ndcg:9.3f}{written.recall:12.3f}{short.ndcg:9.3f}{short.recall:12.3f}"
            f"{short.ndcg - written.ndcg:+9.3f}{short.recall - written.recall:+12.3f}"
            f"{written.failed:9}{short.failed:7}"
        )


def _print_kept_shares(
    sample: Sample, sentences: Sequence[Sequence[str]], embeddings: np.ndarray, forms: Sequence[_Form]
) -> None:
    """Print which share of the relevant, irrelevant and other passages each minimum similarity keeps."""
    groups = [
        group
        for form in forms
        for group in _group_similarities(sample, _passage_similarities(form.embeddings, sentences, embeddings))
    ]
    print("\nShare of passages kept by a minimum similarity")
    print(f"{'':10}{'as written':>33}{'short':>33}")
    print(f"{'minimum':10}{f'{"relevant":>11}{"irrelevant":>12}{"other":>10}' * 2}")
    for minimum in _MINIMUM_SIMILARITIES:
        shares = [kept_share(group, minimum) for group in groups]
        print(f"{minimum:<10.2f}" + "".join(f"{share:{width}.3f}" for share, width in zip(shares, (11, 12, 10) * 2)))
    print(flush=True)


def _passage_similarities(
    questions: np.ndarray, sentences: Sequence[Sequence[str]], embeddings: np.ndarray
) -> np.ndarray:
    """Return the similarity of each question (row) to the closest sentence of each passage (column)."""
    counts = np.array([len(contents) for contents in sentences])
    # A passage without sentences is never found, so it keeps the lowest similarity.
    has_sentences = counts > 0
    starts = (np.cumsum(counts) - counts)[has_sentences]
    similarities = np.full((len(questions), len(sentences)), -1, dtype=np.float32)
    for start in range(0, len(questions), _QUESTIONS_PER_CHUNK):
        chunk = slice(start, start + _QUESTIONS_PER_CHUNK)
        similarities[chunk, has_sentences] = np.maximum.reduceat(questions[chunk] @ embeddings.T, starts, axis=1)
    return similarities


def _group_similarities(sample: Sample, similarities: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return the similarities of the relevant, the irrelevant and the other passages.

    Passages that were judged for no question count as other passages for every question.
    """
    columns = {passage.id: n for n, passage in enumerate(sample.passages)}
    relevant = [(n, columns[id_]) for n, question in enumerate(sample.questions) for id_ in question.relevant]
    irrelevant = [(n, columns[id_]) for n, question in enumerate(sample.questions) for id_ in question.irrelevant]
    judged = {column for _, column in (*relevant, *irrelevant)}
    others = [column for column in columns.values() if column not in judged]
    return (
        similarities[tuple(np.array(relevant, dtype=int).reshape(-1, 2).T)],
        similarities[tuple(np.array(irrelevant, dtype=int).reshape(-1, 2).T)],
        similarities[:, others].ravel(),
    )
