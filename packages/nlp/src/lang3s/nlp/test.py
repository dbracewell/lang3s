"""test module."""

from pathlib import Path

from lang3s.core.io.format import FileFormat
from lang3s.core.retries import retry
from lang3s.nlp.pipeline import build_pipeline, coref_pipeline_step, ner_pipeline_step


@retry()
def do_stuff():
    reader = FileFormat.FILE_LINES.reader()
    corpus = reader(file_path=Path("/Users/david/prj/data/news.jsonl"))
    pipeline = build_pipeline(
        steps=[
            ner_pipeline_step,
            coref_pipeline_step,
        ],
        task_runner="process",
    )
    for batch in pipeline(corpus, batch_size=100, max_workers=10):
        for doc in batch:
            for ent in doc.text.entities:
                print(f"{ent.content} ({ent.type_})")


if __name__ == "__main__":
    do_stuff()
