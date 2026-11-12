from lang3s.nlp.schema import AnnotationTypes, Document
from lang3s.nlp.serialization import deserialize, serialize


def test_serialization_roundtrip(tmp_path):
    doc1 = Document.create_text_document(
        document_id="doc-s1",
        document_title="First Document",
        text_content="Apple releases new products.",
        document_metadata={"category": "tech"},
    )
    doc1.text.add_annotation(
        start=0,
        end=1,
        type_=AnnotationTypes.TOKEN,
        value="Apple",
        content="Apple",
        source="core",
        sentence_index=0,
    )
    doc1.text.add_annotation(
        start=0,
        end=1,
        type_=AnnotationTypes.ENTITY,
        value="ORG",
        content="Apple",
        source="core",
        sentence_index=0,
    )

    doc2 = Document.create_text_document(
        document_id="doc-s2",
        document_title="Second Document",
        text_content="Artificial intelligence is transforming society.",
        document_metadata={"category": "ai"},
    )

    output_file = str(tmp_path / "documents.msgpack")
    serialize([doc1, doc2], output_file)

    restored_docs = list(deserialize(output_file))
    assert len(restored_docs) == 2

    r1, r2 = restored_docs
    assert r1.id == "doc-s1"
    assert r1.title == "First Document"
    assert r1.metadata_json == {"category": "tech"}
    assert r1.text.content == "Apple releases new products."
    assert len(r1.text.annotations) == 2
    assert r1.text.annotations[0].content == "Apple"

    assert r2.id == "doc-s2"
    assert r2.title == "Second Document"
    assert r2.metadata_json == {"category": "ai"}
    assert r2.text.content == "Artificial intelligence is transforming society."
