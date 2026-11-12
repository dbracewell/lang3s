"""Core document processing pipeline engine and batch orchestrator.

Constructs and coordinates the multi-stage document processing pipeline:
1. Document ingestion and metadata extraction (`_doc_builder`).
2. Core linguistic analysis via language-specific spaCy models (`core_nlp`).
3. Dense contextualized sentence and token embedding calculation (`_embed_document`).
4. Sequential execution of registered downstream steps (NER, Heavy Tagger, Coreference, Event Extraction).
5. Thread-based or process-based parallel worker execution preserving streaming order.
"""

import os
from collections.abc import Generator, Iterable
from typing import Literal

import numpy as np
import shortuuid

from lang3s.core.extra.itertools import batch_iterable
from lang3s.core.normalizers import normalize_text
from lang3s.core.parallel import multiprocessing_task_runner, threaded_task_runner
from lang3s.core.schema import File
from lang3s.ml.extra.math import normalize

from ..embedding import Embedder, EmbeddingResult, embedding_dtype
from ..schema import Document, Metadata
from .langdetect import detect_language
from .spacy import CoreLanguageProcessor, core_nlp
from .typedefs import Pipeline, PipelineDocument, PipelineStep, Warmupable

__all__ = ["build_pipeline"]


def _embed_document(doc: Document) -> EmbeddingResult:
    """Compute dense token and sentence embeddings for a document and attach them to schema nodes.

    Extracts word token sequences from all sentences in `doc`, passes them to the shared `Embedder`,
    normalizes sentence embeddings, computes a weighted sum for the overall document embedding,
    and assigns embeddings onto individual `token.embedding` and `sentence.embedding` attributes.

    Args:
        doc: The `Document` whose text nodes should be embedded.

    Returns:
        The raw `EmbeddingResult` produced by the transformer embedder.
    """
    embedder = Embedder()
    embedder.model.eval()
    sentences = [[t.content for t in s.tokens] for s in doc.text.sentences]
    result = embedder(
        sentences,
        is_split_into_words=True,
    )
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
    return result


def _processor(
    steps: list[PipelineStep],
    docs: list[Document],
    tasks: Iterable[str] | None,
) -> list[Document]:
    """Execute language-specific core spaCy parsing, compute embeddings, and run all pipeline steps.

    Groups documents by ISO language to batch spaCy pipelines, computes embeddings, and
    iterates through all configured `PipelineStep` instances.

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

    # Wrap documents with embeddings
    embedding_results = list(threaded_task_runner(_embed_document, [(doc,) for doc in docs], max_workers=3))
    pipeline_docs: list[PipelineDocument] = [
        PipelineDocument(document=doc, embedding=embed_result) for doc, embed_result in zip(docs, embedding_results)
    ]

    for step in steps:
        step(pipeline_docs, tasks)
    return docs


def _get_or_create_doc_id(file: File) -> str:
    """Retrieve document ID from file attributes or generate a fresh short UUID.

    Args:
        file: Ingested `File` record.

    Returns:
        A non-empty string document ID.
    """
    return file.doc_id if file.doc_id is not None else shortuuid.uuid()


def _build_base_metadata(file: File, doc_id: str) -> tuple[dict[str, str], str]:
    """Extract metadata dictionary and resolve document title from a File object.

    Args:
        file: Source `File` object.
        doc_id: Unique document identifier.

    Returns:
        Tuple of `(metadata_dict, resolved_title)`.
    """
    metadata: dict[str, str] = {
        Metadata.KIND.value: file.kind.value,
    }

    if file.path is not None:
        metadata["path"] = file.path

    title = file.metadata.pop("title", None)
    if title is None:
        title = os.path.basename(file.path) if file.path is not None else doc_id

    metadata.update(file.metadata)
    return metadata, title


def _doc_builder(file: File) -> Document:
    """Instantiate a Document domain model from an ingested File object, normalizing text.

    Args:
        file: Raw input `File` record.

    Returns:
        Constructed `Document` instance.
    """
    doc_id = _get_or_create_doc_id(file)
    base_metadata, title = _build_base_metadata(file, doc_id)

    language = file.metadata.pop("language", None)
    if language is None:
        language = detect_language(file.content)
    base_metadata[Metadata.LANGUAGE.value] = language

    return Document.create_text_document(
        document_id=doc_id,
        document_title=file.metadata.pop("title", title),
        document_metadata=base_metadata,
        text_content=normalize_text(file.content),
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
            (_doc_builder(file) for file in files),
            batch_size,
        )

        # Fast path: single worker runs inline without executor overhead
        if max_workers == 1:
            for batch in batch_generator:
                yield _processor(steps, batch, tasks)
            return

        runner_exec = multiprocessing_task_runner if task_runner == "process" else threaded_task_runner

        jobs = ((steps, batch, tasks) for batch in batch_generator)
        for batch in runner_exec(_processor, jobs, max_workers=max_workers):
            yield batch

    pipeline.warmup = warmup_pipeline  # type: ignore

    if warmup:
        warmup_pipeline(default_language)

    return pipeline  # type: ignore
