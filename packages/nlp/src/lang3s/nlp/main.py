"""Example script and execution testbed demonstrating end-to-end pipeline execution.

Configures an end-to-end NLP pipeline with heavy sequence tagging, GLiNER NER,
neural and Hobbs coreference resolution, and event extraction, consuming documents
via parallel queue workers.
"""

from pathlib import Path

from lang3s.core.extra.typing import ShutdownEvent
from lang3s.core.io.format import FileFormat
from lang3s.core.logger import get_logger
from lang3s.core.parallel import Event, MultiprocessingManager, QueueSource
from lang3s.core.schema import File
from lang3s.nlp.pipeline import (
    Pipeline,
    build_pipeline,
    coref_pipeline_step,
    event_extraction_step,
    heavy_tagger_step,
    ner_pipeline_step,
)
from lang3s.nlp.schema import Document

logger = get_logger(__name__)
pipeline: Pipeline = build_pipeline(
    steps=[
        heavy_tagger_step,
        ner_pipeline_step,
        coref_pipeline_step,
        event_extraction_step,
    ],
    task_runner="thread",
    warmup=True,
)


def do_stuff(shutdown: ShutdownEvent, queue: QueueSource) -> None:
    """Read documents from disk and push batches into the processing queue.

    Args:
        shutdown: Shutdown notification flag.
        queue: Target inter-process queue source.
    """
    reader = FileFormat.FILE_LINES.reader()
    corpus = reader(file_path=Path("/Users/david/prj/data/news.jsonl"))
    batch = []
    added = 0
    for doc in corpus:
        batch.append(doc)
        added += 1
        if len(batch) >= 20:
            queue.put(Event(payload=batch))
            batch = []
        if added >= 10:
            break
    if batch:
        queue.put(Event(payload=batch))
    queue.stop()


def nlp(batch: Event[list[File]]) -> Event[list[Document]] | None:
    """Process a batch of input files through the NLP pipeline.

    Args:
        batch: Input parallel Event containing a list of File objects.

    Returns:
        Parallel Event containing processed Document objects, or None if terminated.
    """
    if batch.is_terminated or not batch.payload:
        return None
    docs = []
    for b in pipeline(batch.payload, batch_size=len(batch.payload), max_workers=1):
        docs.extend(b)
    return Event(payload=docs)


def manager() -> None:
    """Orchestrate multiprocessing pipeline workers and print processed output."""
    with MultiprocessingManager(workers=3) as manager:
        queue = manager.create_queue()
        manager.submit(do_stuff, queue)
        for event in manager.imap(
            func=nlp,
            source_queue=queue,
        ):
            if event and event.payload:
                for doc in event.payload:
                    for sentence in doc.text.sentences:
                        print(f'"{sentence}"')
                        for frame in sentence.frames:
                            print(frame)
                        for entity in sentence.entities:
                            print(entity)
                        print("\n")


if __name__ == "__main__":
    manager()
