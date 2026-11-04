import pickle

from lang3s.nlp.schemas import Document, Text


def test_document_pickling():
    text = Text(content="Hello world", document_id="doc1", start=0, end=11)
    doc = Document(title="Doc 1", id="doc1", text=text, metadata_json={"language": "en"})

    assert doc.text.document is doc

    dumped = pickle.dumps(doc)
    restored: Document = pickle.loads(dumped)

    assert restored.id == "doc1"
    assert restored.title == "Doc 1"
    assert restored.text.content == "Hello world"
    assert restored.text.document is restored
