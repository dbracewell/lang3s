from collections.abc import Generator, Iterable
from typing import Literal

import numpy as np
from shortuuid import uuid

from lang3s.core.extra.itertools import batch_iterable
from lang3s.core.parallel import multiprocessing_task_runner, threaded_task_runner
from lang3s.core.schema import File
from lang3s.ml.extra.math import normalize
from lang3s.nlp.pipeline.spacy import CoreLanguageProcessor, core_nlp

from ..embedding import Embedder, EmbeddingResult, embedding_dtype
from ..schema import Document, Metadata, Text
from .typedefs import Pipeline, PipelineStep, PiplelineDocument, Warmupable

__all__ = ["build_pipeline"]


def _embed_document(doc: Document) -> EmbeddingResult:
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

        # Assign the token embeddings
        for token, emb in zip(sentence.tokens, word_embeddings):
            token.embedding = emb.astype(embedding_dtype)

    # Document level embedding is the weighted sum of the
    # sentence embeddings
    doc.text.embedding = normalize(doc_emb).astype(embedding_dtype)
    return result


def _processor(
    steps: list[PipelineStep],
    docs: list[Document],
    tasks: Iterable[str] | None,
) -> list[Document]:
    docs_by_language = {}
    for doc in docs:
        docs_by_language.setdefault(doc.language, []).append(doc)
    for lang, lang_docs in docs_by_language.items():
        core_nlp(lang, lang_docs)
    pipeline_docs = [PiplelineDocument(document=doc, embedding=_embed_document(doc)) for doc in docs]
    for step in steps:
        step(pipeline_docs, tasks)
    return docs


def build_pipeline(
    steps: list[PipelineStep] | None = None,
    task_runner: Literal["thread", "process"] | None = None,
    warmup: bool = False,
    default_language: str = "en",
) -> Pipeline:

    if steps is None:
        steps = []
    if task_runner is None:
        task_runner = "thread"

    def warmup_pipeline(language: str = default_language) -> None:
        """Preload all model weights and components into memory."""
        # 1. Warm up core language processor (SpaCy)
        core = CoreLanguageProcessor()
        core.get_pipeline(language)

        Embedder()

        # 2. Warm up each step if it supports warmup
        for step in steps:
            if isinstance(step, Warmupable):  # type:ignore
                step.warmup()  # type: ignore

    def pipeline(
        files: Iterable[File],
        tasks: Iterable[str] | None = None,
        batch_size: int = 1,
        max_workers: int = 1,
    ) -> Generator[list[Document], None, None]:
        docs: list[Document] = []

        for file in files:
            doc = Document(
                id=uuid(),
                title=file.metadata.get("title", ""),
                text=Text(content=file.content, document_id="1", start=0, end=len(file.content)),
                metadata_json=file.metadata,
            )
            docs.append(doc)

        batch_generator = batch_iterable(docs, batch_size)

        if max_workers == 1:
            for batch in batch_generator:
                yield _processor(steps, batch, tasks)
            return

        runner_exec = multiprocessing_task_runner if task_runner == "process" else threaded_task_runner

        jobs = ((_processor, (steps, batch, tasks), {}) for batch in batch_generator)
        for batch in runner_exec(jobs, max_workers=max_workers):
            yield batch

    pipeline.warmup = warmup_pipeline  # type: ignore

    if warmup:
        warmup_pipeline(default_language)

    return pipeline  # type: ignore
