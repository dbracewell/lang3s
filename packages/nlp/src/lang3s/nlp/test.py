"""test module."""

import asyncio
from pathlib import Path

from lang3s.core.io.format import FileFormat
from lang3s.core.parallel import AsyncManager, Event, QueueSource, RedisQueueSource
from lang3s.core.retries import retry
from lang3s.nlp.pipeline import build_pipeline, coref_pipeline_step, ner_pipeline_step
from lang3s.nlp.pipeline.core import File
from lang3s.nlp.schema import Document


@retry()
def do_stuff(stop_event, queue: QueueSource):
    reader = FileFormat.FILE_LINES.reader()
    corpus = reader(file_path=Path("/Users/david/prj/data/news.jsonl"))
    batch = []
    for doc in corpus:
        batch.append(doc)
        if len(batch) >= 100:
            queue.put(batch)
            batch.clear()
    if batch:
        queue.put(Event(payload=batch))
    queue.stop()


async def nlp(batch: Event[list[File]]) -> Event[list[Document]] | None:
    if batch.is_terminated:
        return None

    payload = batch.payload or []
    if len(payload) > 0 and not isinstance(payload[0], File):
        batch.payload = [File.model_validate(f) for f in payload]

    pipeline = build_pipeline(
        steps=[
            ner_pipeline_step,
            coref_pipeline_step,
        ],
        task_runner="thread",
    )
    docs = []
    for b in pipeline(batch.payload, batch_size=len(batch.payload), max_workers=1):
        docs.extend(b)
    return Event(payload=docs)


async def manager():
    async with AsyncManager(workers=10) as manager:
        queue = RedisQueueSource(
            workers=10,
            queue_name="temp",
            payload_model=File,
        )
        manager.submit(do_stuff, queue)
        docs = []
        async for event in manager.imap(
            func=nlp,
            source_queue=queue,
        ):
            if event and event.payload:
                docs.extend(event.payload)

        for doc in docs:
            print(doc.text.content[:64], doc.text.entities)


if __name__ == "__main__":
    asyncio.run(manager())
