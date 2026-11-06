from collections.abc import Generator
from typing import Iterable, Literal

from shortuuid import uuid

from lang3s.core.extra.itertools import batch_iterable
from lang3s.core.parallel import multiprocessing_task_runner, threaded_task_runner
from lang3s.core.schema import File
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema.text import Text

from ..schema import Document
from .typedefs import Pipeline, PipelineStep


def _processor(steps: list[PipelineStep], docs: list[Document]) -> list[Document]:
    core_nlp(docs[0].language, docs)
    for step in steps:
        for doc in docs:
            step(doc)
    return docs


def build_pipeline(
    steps: list[PipelineStep] | None = None,
    task_runner: Literal["thread", "process"] | None = None,
) -> Pipeline:

    if steps is None:
        steps = []
    if task_runner is None:
        task_runner = "thread"

    def pipeline(
        files: Iterable[File],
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
                yield _processor(steps, batch)
            return

        runner_exec = multiprocessing_task_runner if task_runner == "process" else threaded_task_runner

        tasks = ((_processor, (steps, batch), {}) for batch in batch_generator)
        for batch in runner_exec(tasks, max_workers=max_workers):
            yield batch

    return pipeline
