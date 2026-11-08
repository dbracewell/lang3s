"""test module."""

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


def do_stuff(shutdown: ShutdownEvent, queue: QueueSource):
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
    if batch.is_terminated or not batch.payload:
        return None
    docs = []
    for b in pipeline(batch.payload, batch_size=len(batch.payload), max_workers=1):
        docs.extend(b)
    return Event(payload=docs)


def manager():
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
                        print(sentence)
                        # for ent in sentence.entities:
                        # if ent.source == "coref":
                        # print(ent, ent.coref)
                        for frame in sentence.frames:
                            print(frame)
                        print("\n")


if __name__ == "__main__":
    manager()
