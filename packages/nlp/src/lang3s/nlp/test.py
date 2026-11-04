"""test module."""

from lang3s.core.tasks.mprocess import MultiprocessTaskRunner

from .pipeline import build_pipeline
from .schemas import Document, Text

if __name__ == "__main__":
    texts = [
        "Hello world! This is a test document.",
        "Another example text for testing.",
        "Yet another text to be processed.",
        "And one more text for the sake of it.",
    ]

    docs: list[Document] = []
    for text in texts:
        docs.append(
            Document(
                title="Example",
                id="1",
                text=Text(
                    content=text,
                    document_id="1",
                    start=0,
                    end=1,
                ),
                metadata_json={"language": "en"},
            )
        )

    def step(doc: Document) -> None:
        doc["processed"] = True

    pipeline = build_pipeline(
        steps=[step],
        task_runner=MultiprocessTaskRunner(
            max_workers=4,
            mp_context="fork",
        ),
    )

    pipeline(docs)
    for doc in docs:
        for a in doc.text.annotations:
            print(a.type_, a.start, a.end, a.content)
