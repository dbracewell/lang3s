import numpy as np
import pytest
import torch

from lang3s.nlp.embedding import EmbeddingResult, SentenceTokenMapping
from lang3s.nlp.language import get_language
from lang3s.nlp.pipeline.heavy_tagger.task import bio_to_spans, decode_token_labels, repair_bio_seq
from lang3s.nlp.schema import Document
from lang3s.nlp.serialization import deserialize, serialize


def test_language_resources_and_fallback():
    english = get_language("en")
    assert english.is_person_pronoun("SHE")
    assert not english.is_person_pronoun("table")
    expansions = english.acronym_expansions
    expansions["api"] = "changed"
    assert english.acronym_expansions["api"] != "changed"
    assert not get_language("ja").uses_whitespace
    assert get_language("fr").uses_whitespace


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        (["B-PER", "I-PER", "O", "I-ORG"], [("PER", 0, 2), ("ORG", 3, 4)]),
        (["I-PER", "I-PER", "I-ORG"], [("PER", 0, 2), ("ORG", 2, 3)]),
        (["O", "B-X", "B-X"], [("X", 1, 2), ("X", 2, 3)]),
    ],
)
def test_bio_repair_and_spans(labels, expected):
    assert bio_to_spans(repair_bio_seq(labels)) == expected


def test_decode_token_labels_collapses_subwords_and_ignores_mask():
    logits = torch.tensor([[[5.0, 0.0], [0.0, 5.0], [5.0, 0.0], [0.0, 5.0], [0.0, 5.0]]])
    mask = torch.tensor([[1, 1, 1, 1, 0]])
    result = decode_token_labels(logits, mask, [[None, 0, 0, 1, 2]], {0: "O", 1: "I-PER"})
    assert result == [[("PER", 0, 2)]]


def test_embedding_batch_and_padding():
    embeddings = EmbeddingResult(
        word_embeddings=[np.zeros((1, 2)), np.zeros((2, 2))],
        sentence_embeddings=[np.ones(2), np.zeros(2)],
        token_embeddings=[np.array([[1.0, 2.0]]), np.array([[3.0, 4.0], [5.0, 6.0]])],
        mapping=[SentenceTokenMapping(1, [0]), SentenceTokenMapping(2, [0, 1])],
    )
    padded, mask = embeddings.padded_token_embeddings_with_mask()
    np.testing.assert_array_equal(padded, [[[1, 2], [0, 0]], [[3, 4], [5, 6]]])
    np.testing.assert_array_equal(mask, [[True, False], [True, True]])
    assert len(embeddings.batch(1, 2).mapping) == 1


def test_document_serialization_round_trip(tmp_path):
    documents = [
        Document.create_text_document(document_id=str(i), document_title="Title", text_content="Hello")
        for i in range(2)
    ]
    path = tmp_path / "docs.msgpack"
    serialize(documents, str(path))
    restored = list(deserialize(str(path)))
    assert [(d.id, d.text.content) for d in restored] == [("0", "Hello"), ("1", "Hello")]
    assert all(d.text.document is d for d in restored)


def test_annotation_span_removal_and_cache():
    doc = Document.create_text_document(document_id="doc", document_title="Title", text_content="Hello world")
    text = doc.text
    for index, (word, start, end) in enumerate([("Hello", 0, 5), ("world", 6, 11)]):
        text.add_annotation(
            content=word,
            start=index,
            end=index + 1,
            sentence_index=0,
            type_="token",
            value="WORD",
            source="core",
            metadata_json={"start_char": start, "end_char": end},
        )
    span = text.create_span(0, 2, "test")
    assert span.content == "Hello world"
    assert [token.content for token in span.tokens] == ["Hello", "world"]
    assert text.get_token_for_char_offset(7).content == "world"
    text.attach_annotation(span)
    assert text.get_annotation(span.id) is span
    text.remove_annotations(sources=["test"])
    assert text.get_annotation(span.id) is None
    assert [token.content for token in text.tokens] == ["Hello", "world"]


def test_english_social_media_entities():
    from lang3s.nlp.pipeline.spacy import core_nlp

    doc = Document.create_text_document(
        document_id="social",
        document_title="Social",
        text_content="Check out #nlp and @openai at https://openai.com today.",
    )
    core_nlp("en", [doc])
    assert doc["hashtags"] == ["nlp"]
    assert doc["mentions"] == ["openai"]
    assert doc["urls"] == ["https://openai.com/"]
    social_entities = [a for a in doc.text.entities if a.value in ("hashtag", "mention", "url")]
    assert len(social_entities) == 3
