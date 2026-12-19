"""Core document processing pipeline engine and batch orchestrator.

Constructs and coordinates the multi-stage document processing pipeline:
1. Document ingestion and metadata extraction (`_doc_builder`).
2. Core linguistic analysis via language-specific spaCy models (`core_nlp`).
3. Dense contextualized sentence and token embedding calculation (`_embed_document`).
4. Sequential execution of registered downstream steps (NER, Heavy Tagger, Coreference, Event Extraction).
5. Thread-based or process-based parallel worker execution preserving streaming order.
"""

import os
from collections.abc import Callable, Generator, Iterable
from typing import Any, Literal

import numpy as np
import shortuuid

from lang3s.core.extra.itertools import batch_iterable
from lang3s.core.io.mime_type import is_text_mime_type
from lang3s.core.io.parser import parse
from lang3s.core.logger import get_logger
from lang3s.core.parallel import multiprocessing_task_runner, threaded_task_runner
from lang3s.core.schema import File
from lang3s.ml.extra.math import normalize

from ..embedding import Embedder, EmbeddingResult, embedding_dtype
from ..schema import AnnotationTypes, Document, Metadata, mean_token_embedding
from .langdetect import detect_language
from .spacy import CoreLanguageProcessor, core_nlp
from .typedefs import Pipeline, PipelineDocument, PipelineStep, Warmupable

__all__ = ["annotate_parsed", "build_pipeline", "pre_coref_steps"]

logger = get_logger(__name__)


def _assign_document_embeddings(doc: Document, result: EmbeddingResult) -> None:
    """Attach sentence, token, and weighted document-level embeddings onto `doc`, then back-fill span embeddings."""
    if not result.sentence_embeddings:
        return

    doc_emb = np.zeros(result.sentence_embeddings[0].shape[-1], dtype=embedding_dtype)

    for sentence, word_embeddings, sentence_embedding in zip(
        doc.text.sentences,
        result.word_embeddings,
        result.sentence_embeddings,
    ):
        sentence.embedding = normalize(sentence_embedding).astype(embedding_dtype)
        weight: int = sentence[Metadata.WEIGHT.value]  # type: ignore
        if weight > 0:
            doc_emb += sentence_embedding * float(weight)

        # Assign token embeddings
        for token, emb in zip(sentence.tokens, word_embeddings):
            token.embedding = emb.astype(embedding_dtype)

    # Document-level embedding is the normalized weighted sum of sentence embeddings
    doc.text.embedding = normalize(doc_emb).astype(embedding_dtype)
    _backfill_span_embeddings(doc)


def _backfill_span_embeddings(doc: Document) -> None:
    """Give every span annotation without an embedding (None or all zero) the mean embedding of its tokens.

    Spans such as spaCy noun chunks and entities are created before token embeddings exist, so they start with the
    default zero vector. Tokens and sentences are skipped, and non-zero span embeddings are left untouched.
    """
    tokens = doc.text.tokens
    for annotation in doc.text.annotations:
        if annotation.type_ in (AnnotationTypes.TOKEN, AnnotationTypes.SENTENCE):
            continue
        if annotation.embedding is not None and np.any(annotation.embedding):
            continue
        mean = mean_token_embedding(tokens[annotation.start : annotation.end])
        if mean is not None:
            annotation.embedding = mean.astype(embedding_dtype)


def _embed_documents(docs: list[Document]) -> list[EmbeddingResult]:
    """Batch-compute token and sentence embeddings across multiple documents in a single Embedder pass.

    Flattens all sentences across `docs`, executes a single batched `Embedder` inference pass,
    slices the resulting `EmbeddingResult` back per document, and attaches sentence, token,
    and document embeddings onto each `Document`.

    Args:
        docs: Batch of `Document` instances whose text nodes should be embedded.

    Returns:
        List of per-document `EmbeddingResult` instances aligned with `docs`.
    """
    if not docs:
        return []

    embedder = Embedder()
    embedder.model.eval()

    all_sentences: list[list[str]] = []
    doc_ranges: list[tuple[int, int]] = []

    for doc in docs:
        start = len(all_sentences)
        doc_sentences = [[t.content for t in s.tokens] for s in doc.text.sentences]
        all_sentences.extend(doc_sentences)
        doc_ranges.append((start, len(all_sentences)))

    batch_result = embedder(
        all_sentences,
        is_split_into_words=True,
    )

    results: list[EmbeddingResult] = []
    for doc, (start, end) in zip(docs, doc_ranges):
        doc_result = EmbeddingResult(
            word_embeddings=batch_result.word_embeddings[start:end],
            sentence_embeddings=batch_result.sentence_embeddings[start:end],
            token_embeddings=batch_result.token_embeddings[start:end],
            mapping=batch_result.mapping[start:end],
        )
        _assign_document_embeddings(doc, doc_result)
        results.append(doc_result)

    return results


def pre_coref_steps() -> list[PipelineStep]:
    """The steps that run before coref in production, in order: the heavy tagger, then NER.

    This is the single definition shared by the production pipeline, the coref ranker trainer and ``coref-eval``.
    Embedding is not a step: ``annotate_parsed`` (and so ``build_pipeline``) embeds documents before running steps.
    Only the heavy tagger and GLiNER NER step modules are imported lazily here, so importing this module does not load
    them; this module already imports the embedder (transformers) at module scope.

    Returns:
        A fresh list of the pre-coref ``PipelineStep`` objects.
    """
    from .heavy_tagger import heavy_tagger_step
    from .ner import ner_pipeline_step

    return [heavy_tagger_step, ner_pipeline_step]


def annotate_parsed(
    docs: list[Document],
    steps: list[PipelineStep],
    *,
    tasks: Iterable[str] | None = None,
    embed: Callable[[list[Document]], list[EmbeddingResult]] = _embed_documents,
) -> None:
    """Embed already-parsed documents and run each step on them in order, without parsing them again.

    Args:
        docs: Documents already parsed by ``core_nlp``; they are annotated in place.
        steps: ``PipelineStep`` callables to run in sequence.
        tasks: Optional sub-task filters for steps that support task selection.
        embed: Computes one ``EmbeddingResult`` per document (defaults to ``_embed_documents``).
    """
    embedding_results = embed(docs)
    pipeline_docs: list[PipelineDocument] = [
        PipelineDocument(document=doc, embedding=embed_result)
        for doc, embed_result in zip(docs, embedding_results, strict=True)
    ]

    task_list = list(tasks) if tasks is not None else None
    for step in steps:
        step(pipeline_docs, task_list)


def _processor(
    steps: list[PipelineStep],
    docs: list[Document],
    tasks: Iterable[str] | None,
) -> list[Document]:
    """Execute language-specific core spaCy parsing, then embed and run all pipeline steps (``annotate_parsed``).

    Args:
        steps: List of `PipelineStep` callables to execute in sequence.
        docs: Batch of `Document` instances to process.
        tasks: Optional sub-task filters for steps that support task selection.

    Returns:
        The enriched list of `Document` objects.
    """
    docs_by_language: dict[str, list[Document]] = {}
    for doc in docs:
        docs_by_language.setdefault(doc.language, []).append(doc)
    for lang, lang_docs in docs_by_language.items():
        core_nlp(lang, lang_docs)

    annotate_parsed(docs, steps, tasks=tasks)
    return docs


def _get_or_create_doc_id(file: File) -> str:
    """Retrieve document ID from file attributes or generate a fresh short UUID.

    Args:
        file: Ingested `File` record.

    Returns:
        A non-empty string document ID.
    """
    return file.doc_id if file.doc_id is not None else shortuuid.uuid()


def _build_base_metadata(
    file: File,
    doc_id: str,
    parsed_metadata: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    """Extract metadata dictionary and resolve document title from a File object and parsed metadata.

    Args:
        file: Source `File` object.
        doc_id: Unique document identifier.
        parsed_metadata: Optional metadata dictionary extracted during parsing.

    Returns:
        Tuple of `(metadata_dict, resolved_title)`.
    """
    metadata: dict[str, Any] = {
        Metadata.MIME_TYPE.value: file.mime_type,
    }

    if file.path is not None:
        metadata[Metadata.PATH.value] = file.path

    merged_meta = dict(file.metadata)
    if parsed_metadata:
        merged_meta.update(parsed_metadata)

    title = merged_meta.pop("title", None)
    if title is None:
        title = os.path.basename(file.path) if file.path is not None else doc_id

    metadata.update(merged_meta)
    return metadata, str(title)


def _doc_builder(file: File) -> Document | None:
    """Parse an ingested `File` and instantiate a normalized `Document`, skipping non-textual inputs.

    Args:
        file: Raw input `File` record.

    Returns:
        Constructed `Document` instance, or None when the input is non-textual or unsupported.
    """
    if not is_text_mime_type(file.mime_type):
        logger.warning(
            "Ignoring non-textual file (doc_id=%s, path=%s, mime_type=%s)",
            file.doc_id,
            file.path,
            file.mime_type,
        )
        return None

    try:
        parsed = parse(mime_type=file.mime_type, text=file.content)
    except NotImplementedError:
        logger.warning(
            "Ignoring unsupported file MIME type (doc_id=%s, path=%s, mime_type=%s)",
            file.doc_id,
            file.path,
            file.mime_type,
        )
        return None

    doc_id = _get_or_create_doc_id(file)
    base_metadata, title = _build_base_metadata(file, doc_id, parsed_metadata=parsed.metadata)

    language = base_metadata.pop("language", None)
    if language is None:
        language = detect_language(parsed.content)
    base_metadata[Metadata.LANGUAGE.value] = language

    return Document.create_text_document(
        document_id=doc_id,
        document_title=title,
        document_metadata=base_metadata,
        text_content=parsed.content,
    )


def build_pipeline(
    steps: list[PipelineStep] | None = None,
    task_runner: Literal["thread", "process"] | None = None,
    warmup: bool = False,
    default_language: str = "en",
) -> Pipeline:
    """Construct an end-to-end batched document processing pipeline.

    Args:
        steps: Ordered sequence of `PipelineStep` instances (e.g. NER, Heavy Tagger, Coreference).
        task_runner: Parallelism execution model ('thread' for ThreadPool or 'process' for ProcessPool).
        warmup: If True, immediately preloads spaCy and step models into memory.
        default_language: ISO language code for warmup (defaults to 'en').

    Returns:
        A callable `Pipeline` object with an attached `.warmup()` method.
    """
    if steps is None:
        steps = []
    if task_runner is None:
        task_runner = "thread"

    def warmup_pipeline(language: str = default_language) -> None:
        """Preload all model weights, spaCy pipelines, and step caches into memory.

        Args:
            language: Target ISO language code to warm up.
        """
        # 1. Warm up core language processor (SpaCy)
        core = CoreLanguageProcessor()
        core.get_pipeline(language)

        Embedder()

        # 2. Warm up each step if it implements the Warmupable protocol
        for step in steps:
            if isinstance(step, Warmupable):  # type:ignore
                step.warmup()  # type: ignore

    def pipeline(
        files: Iterable[File],
        tasks: Iterable[str] | None = None,
        batch_size: int = 1,
        max_workers: int = 1,
    ) -> Generator[list[Document], None, None]:
        """Convert input files into documents and yield processed document batches.

        Args:
            files: Stream of `File` objects to process.
            tasks: Optional subset of sub-task names to run.
            batch_size: Batch size for document chunking.
            max_workers: Concurrency level. If 1, runs inline synchronously.

        Yields:
            Lists of processed `Document` objects.
        """
        # docs: list[Document] = []
        # for file in files:
        #     docs.append(_doc_builder(file))

        batch_generator = batch_iterable(
            (doc for file in files if (doc := _doc_builder(file)) is not None),
            batch_size,
        )

        task_list = list(tasks) if tasks is not None else None

        # Fast path: single worker runs inline without executor overhead
        if max_workers == 1:
            for batch in batch_generator:
                yield _processor(steps, batch, task_list)
            return

        runner_exec = multiprocessing_task_runner if task_runner == "process" else threaded_task_runner

        jobs = ((steps, batch, task_list) for batch in batch_generator)
        for batch in runner_exec(_processor, jobs, max_workers=max_workers):
            yield batch

    pipeline.warmup = warmup_pipeline  # type: ignore

    if warmup:
        warmup_pipeline(default_language)

    return pipeline  # type: ignore
