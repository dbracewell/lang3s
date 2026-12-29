"""Example script and execution testbed demonstrating end-to-end pipeline execution.

Configures an end-to-end NLP pipeline with heavy sequence tagging, GLiNER NER,
neural and Hobbs coreference resolution, and event extraction, consuming documents
via parallel queue workers.

Usage: python -m lang3s.nlp.main DOCUMENTS.jsonl
"""

import sys
import time
import warnings
from pathlib import Path

from lang3s.core.extra.typing import ShutdownEvent
from lang3s.core.formatters import format_duration
from lang3s.core.io.format import FileFormat
from lang3s.core.logger import get_logger
from lang3s.core.parallel import Event, MultiprocessingManager, QueueSource
from lang3s.core.schema import File
from lang3s.nlp.pipeline.core import build_pipeline, pre_coref_steps
from lang3s.nlp.pipeline.coref.pipeline_step import coref_pipeline_step
from lang3s.nlp.pipeline.event import event_extraction_step
from lang3s.nlp.pipeline.keyword import keyphrase_extraction_step
from lang3s.nlp.pipeline.topic import Lang3sTopicModel
from lang3s.nlp.pipeline.topic.naming import generate_topic_keyphrase_names
from lang3s.nlp.pipeline.typedefs import Pipeline
from lang3s.nlp.schema import Document

warnings.filterwarnings("ignore")
logger = get_logger(__name__)
# pipeline: Pipeline = build_pipeline(
#     steps=[
#         # heavy_tagger_step,
#         # ner_pipeline_step,
#         # coref_pipeline_step,
#         # event_extraction_step,
#         keyphrase_extraction_step,
#     ],
#     task_runner="thread",
#     warmup=True,
# )


def do_stuff(shutdown: ShutdownEvent, queue: QueueSource, path: Path) -> None:
    """Read documents from disk and push batches into the processing queue.

    Args:
        shutdown: Shutdown notification flag.
        queue: Target inter-process queue source.
        path: File with one document per line.
    """
    reader = FileFormat.FILE_LINES.reader()
    corpus = reader(file_path=path)
    batch = []
    added = 0
    for doc in corpus:
        batch.append(doc)
        added += 1
        if len(batch) >= 100:
            queue.put(Event(payload=batch))
            batch = []
    if batch:
        queue.put(Event(payload=batch))
    queue.stop()


_default_pipeline: Pipeline | None = None


def _get_default_pipeline() -> Pipeline:
    global _default_pipeline
    if _default_pipeline is None:
        _default_pipeline = build_pipeline(
            steps=[
                *pre_coref_steps(),
                coref_pipeline_step,
                event_extraction_step,
                keyphrase_extraction_step,
            ],
            task_runner=None,
            warmup=False,
        )
    return _default_pipeline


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
    pipeline_fn = _get_default_pipeline()
    for b in pipeline_fn(batch.payload, batch_size=len(batch.payload), max_workers=1):
        docs.extend(b)
    return Event(payload=docs)


def manager(path: Path) -> None:
    """Orchestrate multiprocessing pipeline workers and print processed output.

    Args:
        path: File with one document per line.
    """
    topic_model = Lang3sTopicModel()
    with MultiprocessingManager(workers=3) as manager:
        queue = manager.create_queue()
        manager.submit(do_stuff, queue, path)
        for event in manager.imap(
            func=nlp,
            source_queue=queue,
        ):
            if event and event.payload:
                topic_model.partial_fit(event.payload)

    topic_model.flush()
    generate_topic_keyphrase_names(topic_model.topics)
    for topic in topic_model.topics:
        logger.info(f"Topic: {topic.name}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m lang3s.nlp.main DOCUMENTS.jsonl")
    reader = FileFormat.FILE_LINES.reader()
    corpus = reader(file_path=Path(sys.argv[1]))

    pipeline: Pipeline = build_pipeline(
        steps=[
            *pre_coref_steps(),
            coref_pipeline_step,
            event_extraction_step,
            keyphrase_extraction_step,
        ],
        task_runner="process",
        warmup=True,
    )

    logger.info("Starting pipeline processing...")
    start = time.perf_counter()
    for b in pipeline(
        corpus,
        batch_size=100,
        max_workers=3,
    ):
        for doc in b:
            for sentence in doc.text.sentences:
                print(f"Sentence: {sentence}")
                for event in sentence.frames:
                    print(
                        f"Event: {event.trigger} | Type: {event.type_} | Agent: {event.agent} "
                        f"| Patient: {event.patient} | Time: {event.time} "
                        f"| Location: {event.location} | Complement: {event.complement}"
                    )
                print()
        # print(b[0].text.annotations_of_type(AnnotationTypes.PHRASE_CHUNK))

    end = time.perf_counter()
    logger.info(f"Total processing time: {format_duration(start, end)}")
