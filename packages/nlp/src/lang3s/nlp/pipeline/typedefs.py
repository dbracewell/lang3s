from typing import Protocol

from lang3s.nlp.schemas import Document


class PipelineStep(Protocol):
    def __call__(self, doc: Document) -> None: ...


class Pipeline(Protocol):
    def __call__(self, docs: list[Document]) -> None: ...
