import numpy as np
from lang3s.services.common.adapters import db_to_document, document_to_db
from pgvector import HalfVector

from lang3s.nlp.schema import Document


def test_document_adapters_roundtrip():
    doc = Document.create_text_document(
        document_id="doc-test-1",
        document_title="Sample Document",
        text_content="Natural language processing is fun.",
        document_metadata={"source": "test", "language": "en"},
    )
    doc.text.add_annotation(
        start=0,
        end=6,
        type_="sentence",
        value="sentence",
        content="Natural language processing is fun.",
        source="core",
        sentence_index=0,
    )
    tokens_text = ["Natural", "language", "processing", "is", "fun", "."]
    for i, tok in enumerate(tokens_text):
        doc.text.add_annotation(
            start=i,
            end=i + 1,
            type_="token",
            value=tok,
            content=tok,
            source="core",
            sentence_index=0,
            metadata_json={"lemma": tok.lower()},
        )
    doc.text.add_annotation(
        start=0,
        end=3,
        type_="entity",
        value="CONCEPT",
        content="Natural language processing",
        source="core",
        sentence_index=0,
    )

    db_model = document_to_db(doc)

    assert db_model.id == "doc-test-1"
    assert db_model.title == "Sample Document"
    assert db_model.metadata_json == {"source": "test", "language": "en"}
    assert db_model.text.content == "Natural language processing is fun."
    # Token annotations should be placed at the end to satisfy foreign key constraints
    annotation_types = [a.type_ for a in db_model.text.annotations]
    non_token_count = sum(1 for t in annotation_types if t != "token")
    assert all(t == "token" for t in annotation_types[non_token_count:])

    # Attach HalfVector embeddings for DB conversion back to Document
    emb = HalfVector(np.zeros(128, dtype=np.float32))
    db_model.text.embedding = emb
    for a in db_model.text.annotations:
        a.embedding = emb

    restored = db_to_document(db_model)

    assert restored.id == doc.id
    assert restored.title == doc.title
    assert restored.text.content == doc.text.content
    assert restored.text.document is restored
    assert len(restored.text.annotations) == len(doc.text.annotations)
    assert len(restored.text.tokens) == len(tokens_text)
