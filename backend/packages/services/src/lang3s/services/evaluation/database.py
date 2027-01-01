"""The temporary database that holds a sample while search is scored."""

import secrets
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from itertools import batched
from typing import Any

import numpy as np
from sqlalchemy import URL, Connection, MetaData, Table, create_engine, insert, make_url, text
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.schema import CreateIndex, DropIndex

from lang3s.core import get_logger
from lang3s.services.common.db import sync_database_url
from lang3s.services.common.text_models import (
    ANNOTATION_HNSW_INDEXES,
    DocumentModel,
    TextAnnotationModel,
    TextModel,
)
from lang3s.services.db import ExtensionError, SchemaStepError, create_schema

from .errors import EvaluationError
from .sample import Passage

CURRENT_TOKENIZER = "TokenBigram"
TOKENIZERS = (CURRENT_TOKENIZER, "TokenBigramSplitSymbolAlphaDigit", "TokenMecab")

_CONTENT_INDEX = "idx_text_annotations_content_fts"
_ROWS_PER_INSERT = 1_000

logger = get_logger(__name__)


def describe_error(error: SQLAlchemyError) -> str:
    """Return the error's class and the server's own message.

    The full message is left out, because it may contain the database URL.
    """
    message = getattr(getattr(getattr(error, "orig", None), "diag", None), "message_primary", None)
    return f"{type(error).__name__}: {message}" if message else type(error).__name__


@contextmanager
def temporary_database(server_url: str) -> Iterator[str]:
    """Create a database on the server of ``server_url``, yield its URL, and drop it at the end.

    The database that ``server_url`` names is never connected to.

    Raises:
        EvaluationError: If the database cannot be created or dropped.
    """
    try:
        url = make_url(sync_database_url(server_url))
    except (ArgumentError, ValueError):
        raise EvaluationError("The database URL is invalid. Check DATABASE_URL") from None
    name = f"lang3s_search_check_{secrets.token_hex(8)}"
    try:
        _run_on_server(url, f"CREATE DATABASE {name}")
    except SQLAlchemyError as error:
        raise EvaluationError(
            f"Could not create a temporary database: {describe_error(error)}. "
            "Check DATABASE_URL, and that its user may create databases"
        ) from None
    except BaseException:
        # Interrupted, so the database may exist.
        _drop_after_error(url, name)
        raise
    try:
        yield url.set(database=name).render_as_string(hide_password=False)
    except BaseException:
        _drop_after_error(url, name)
        raise
    _drop(url, name)


def _drop_after_error(url: URL, name: str) -> None:
    """Drop the database. A failure is only logged, so that it does not hide the error that ended the run."""
    try:
        _drop(url, name)
    except EvaluationError as error:
        logger.error("%s", error)


def _drop(url: URL, name: str) -> None:
    try:
        # FORCE closes connections that are still open.
        _run_on_server(url, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    except SQLAlchemyError as error:
        raise EvaluationError(
            f"Could not drop the temporary database {name}: {describe_error(error)}. Drop it by hand"
        ) from None


def _run_on_server(url: URL, statement: str) -> None:
    # Databases cannot be created or dropped in a transaction.
    engine = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            conn.execute(text(statement))
    finally:
        engine.dispose()


def store_passages(
    conn: Connection, passages: Sequence[Passage], sentences: Sequence[Sequence[str]], embeddings: np.ndarray
) -> None:
    """Create the schema and store each passage as a document with one text and its sentences.

    ``sentences`` are those of each passage, and ``embeddings`` has one row for each sentence, in the same order.
    """
    try:
        create_schema(conn)
    except (ExtensionError, SchemaStepError) as error:
        raise EvaluationError(f"Could not set up the temporary database: {error}") from None

    table = _annotations_table()
    # Building these indexes afterwards is much faster than inserting into them.
    vector_indexes = [index for index in table.indexes if index.name in ANNOTATION_HNSW_INDEXES]
    for index in vector_indexes:
        index.drop(conn)

    # Search does not use the embedding of the whole text. Vector indexes leave out zeros.
    no_embedding = np.zeros(embeddings.shape[1], dtype=np.float32)
    _insert(conn, DocumentModel, ({"id": passage.id, "title": passage.title} for passage in passages))
    _insert(
        conn,
        TextModel,
        (
            {"id": f"t{n}", "content": passage.text, "embedding": no_embedding, "document_id": passage.id}
            for n, passage in enumerate(passages)
        ),
    )
    _insert(conn, TextAnnotationModel, _sentence_rows(passages, sentences, embeddings))

    for index in vector_indexes:
        index.create(conn)
    conn.execute(text("ANALYZE documents, texts, text_annotations"))


def _sentence_rows(
    passages: Sequence[Passage], sentences: Sequence[Sequence[str]], embeddings: np.ndarray
) -> Iterator[dict[str, Any]]:
    row = 0
    for n, (passage, contents) in enumerate(zip(passages, sentences, strict=True)):
        for position, content in enumerate(contents):
            id_ = f"s{row}"
            yield {
                "id": id_,
                "content": content,
                "cleaned": content.lower(),
                "normalized": content.upper(),
                "start": position,
                "end": position + 1,
                "type": "sentence",
                "value": "sentence",
                "source": "search-check",
                "mapping": "sentence:sentence",
                "sentence_index": position,
                "sentence_id": id_,
                "is_stopword": False,
                "embedding": embeddings[row],
                "document_id": passage.id,
                "owner_id": f"t{n}",
            }
            row += 1


def _insert(conn: Connection, model: Any, rows: Iterator[dict[str, Any]]) -> None:
    for batch in batched(rows, _ROWS_PER_INSERT):
        conn.execute(insert(model.__table__), list(batch))


def _annotations_table() -> Table:
    table = TextAnnotationModel.__table__
    assert isinstance(table, Table)
    return table


def use_tokenizer(conn: Connection, tokenizer: str) -> None:
    """Rebuild the keyword index with ``tokenizer``. Its other options stay those of the model.

    Raises:
        ValueError: If ``tokenizer`` is not one of ``TOKENIZERS``.
    """
    if tokenizer not in TOKENIZERS:
        raise ValueError(f"{tokenizer!r} is not one of {', '.join(TOKENIZERS)}")
    # A copy, so that the model keeps its own tokenizer.
    copy = _annotations_table().to_metadata(MetaData())
    index = next(index for index in copy.indexes if index.name == _CONTENT_INDEX)
    options = index.dialect_options["postgresql"]
    options["with"] = {**options["with"], "tokenizer": f"'{tokenizer}'"}
    for statement in (DropIndex(index), CreateIndex(index)):
        conn.exec_driver_sql(str(statement.compile(dialect=conn.dialect)))
