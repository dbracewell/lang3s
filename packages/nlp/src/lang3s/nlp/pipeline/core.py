from typing import Iterable

from lang3s.core.tasks import DefaultTaskRunner, TaskRunner
from lang3s.nlp.schemas import Document

from .typedefs import Pipeline, PipelineStep


def _step_processor(steps: list[PipelineStep], doc: Document) -> None:
    for step in steps:
        step(doc)


def build_pipeline(
    steps: list[PipelineStep] | None = None,
    task_runner: TaskRunner | None = None,
) -> Pipeline:
    from .spacy import core_nlp

    if steps is None:
        steps = []
    if task_runner is None:
        task_runner = DefaultTaskRunner()

    def pipeline(docs: Iterable[Document]) -> None:
        docs_by_language = {}
        for doc in docs:
            docs_by_language.setdefault(doc.language, []).append(doc)
        for language, docs in docs_by_language.items():
            core_nlp(language, docs)
        for doc in docs:
            task_runner.submit(_step_processor, steps, doc)
        task_runner.wait()

    return pipeline
