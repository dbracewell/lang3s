import numpy as np
import torch

from lang3s.core import config
from lang3s.nlp.embedding import Embedder
from lang3s.nlp.pipeline.core import _embed_documents  # pyright: ignore[reportPrivateUsage]
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata


class _DummyTokenizerOutput:
    def __init__(self, input_ids: list[list[int]], attention_mask: list[list[int]], word_ids: list[list[int | None]]):
        self._data = {"input_ids": input_ids, "attention_mask": attention_mask}
        self.encodings = [type("Enc", (), {"word_ids": w})() for w in word_ids]

    def __getitem__(self, key: str):
        return self._data[key]

    def __setitem__(self, key: str, value):
        self._data[key] = value


class _DummyTokenizer:
    model_max_length = 16

    def __call__(
        self,
        texts: list[list[str]],
        truncation: bool = False,
        padding: bool = False,
        return_offsets_mapping: bool = False,
        return_attention_mask: bool = True,
        is_split_into_words: bool = False,
    ) -> _DummyTokenizerOutput:
        input_ids: list[list[int]] = []
        attention_mask: list[list[int]] = []
        word_ids: list[list[int | None]] = []

        for sent in texts:
            ids = [101]
            w_ids: list[int | None] = [None]
            for word_idx, word in enumerate(sent):
                # Deterministic token IDs derived from character codes (no cross-sentence dependency)
                base_id = (sum(ord(ch) for ch in word) % 900) + 100
                ids.append(base_id)
                w_ids.append(word_idx)
                if len(word) > 5:
                    ids.append(base_id + 1)
                    w_ids.append(word_idx)
            ids.append(102)
            w_ids.append(None)

            input_ids.append(ids)
            attention_mask.append([1] * len(ids))
            word_ids.append(w_ids)

        return _DummyTokenizerOutput(input_ids=input_ids, attention_mask=attention_mask, word_ids=word_ids)

    def pad(self, features: dict[str, list[list[int]]], return_tensors: str = "pt") -> dict[str, torch.Tensor]:
        max_len = max(len(seq) for seq in features["input_ids"])
        padded_ids = [seq + [0] * (max_len - len(seq)) for seq in features["input_ids"]]
        padded_mask = [mask + [0] * (max_len - len(mask)) for mask in features["attention_mask"]]
        return {
            "input_ids": torch.tensor(padded_ids, dtype=torch.long),
            "attention_mask": torch.tensor(padded_mask, dtype=torch.long),
        }


class _DummyModel(torch.nn.Module):
    def __init__(self, token_dim: int, semantic_dim: int):
        super().__init__()
        torch.manual_seed(42)
        self.embedding = torch.nn.Embedding(1024, token_dim, padding_idx=0)
        self.compressor = torch.nn.Linear(token_dim, semantic_dim, bias=False)

    def forward(self, input_ids: torch.Tensor, attention_mask: torch.Tensor, task: str = "nli"):
        # Position-wise deterministic projection masked by attention_mask so padding has zero effect
        mask = attention_mask.unsqueeze(-1).float()
        base = self.embedding(input_ids) * mask
        hidden_states = [base * (1.0 + 0.1 * layer_idx) for layer_idx in range(5)]
        return {
            "semantic_head": hidden_states[-1],
            "hidden_states": hidden_states,
            "compressor": self.compressor,
        }


def _make_annotated_doc(doc_id: str, sentences: list[tuple[list[str], int]]) -> Document:
    full_words = [w for words, _ in sentences for w in words]
    doc = Document.create_text_document(
        document_id=doc_id,
        document_title=doc_id,
        text_content=" ".join(full_words),
    )
    tok_offset = 0
    for sent_idx, (words, weight) in enumerate(sentences):
        sent_ann = doc.text.add_annotation(
            content=" ".join(words),
            start=tok_offset,
            end=tok_offset + len(words),
            sentence_index=sent_idx,
            type_=AnnotationTypes.SENTENCE,
            value="sentence",
            source="test",
            metadata_json={Metadata.WEIGHT.value: weight},
        )
        assert sent_ann is not None
        for word in words:
            doc.text.add_annotation(
                content=word,
                start=tok_offset,
                end=tok_offset + 1,
                sentence_index=sent_idx,
                type_=AnnotationTypes.TOKEN,
                value="NOUN",
                source="test",
            )
            tok_offset += 1
    return doc


def test_batched_embed_documents_matches_single_document(monkeypatch):
    fake_embedder = object.__new__(Embedder)
    fake_embedder.tokenizer = _DummyTokenizer()
    fake_embedder.model = _DummyModel(  # pyright: ignore[reportAttributeAccessIssue]
        token_dim=config.token_embedding_dimension,
        semantic_dim=config.semantic_embedding_dimension,
    )
    fake_embedder.model.eval()
    fake_embedder._device = "cpu"  # pyright: ignore[reportPrivateUsage]
    fake_embedder.max_length = 16
    fake_embedder.stride = 4

    monkeypatch.setattr("lang3s.nlp.pipeline.core.Embedder", lambda: fake_embedder)

    def build_test_docs() -> list[Document]:
        return [
            _make_annotated_doc(
                "doc1",
                [
                    (["Artificial", "intelligence", "transforms", "modern", "software", "engineering"], 2),
                    (["Batched", "inference", "improves", "throughput"], 1),
                ],
            ),
            _make_annotated_doc(
                "doc2",
                [
                    (["Short", "sentence"], 1),
                    (
                        [
                            "This",
                            "sentence",
                            "is",
                            "intentionally",
                            "long",
                            "enough",
                            "to",
                            "span",
                            "multiple",
                            "overlapping",
                            "chunks",
                            "during",
                            "tokenization",
                            "and",
                            "encoding",
                        ],
                        3,
                    ),
                    (["Final", "closing", "remark"], 1),
                ],
            ),
            _make_annotated_doc(
                "doc3",
                [
                    (["Single", "sentence", "document", "example"], 1),
                ],
            ),
        ]

    docs_single = build_test_docs()
    docs_batched = build_test_docs()

    single_results = [_embed_documents([doc])[0] for doc in docs_single]
    batched_results = _embed_documents(docs_batched)

    assert len(batched_results) == len(single_results)

    for doc_s, doc_b, res_s, res_b in zip(docs_single, docs_batched, single_results, batched_results):
        # 1. Verify EmbeddingResult outputs match
        assert len(res_s.sentence_embeddings) == len(res_b.sentence_embeddings)
        assert len(res_s.word_embeddings) == len(res_b.word_embeddings)
        assert len(res_s.token_embeddings) == len(res_b.token_embeddings)
        assert res_s.mapping == res_b.mapping

        for s_emb, b_emb in zip(res_s.sentence_embeddings, res_b.sentence_embeddings):
            np.testing.assert_allclose(s_emb, b_emb, rtol=1e-5, atol=1e-6)
        for s_word, b_word in zip(res_s.word_embeddings, res_b.word_embeddings):
            np.testing.assert_allclose(s_word, b_word, rtol=1e-5, atol=1e-6)
        for s_tok, b_tok in zip(res_s.token_embeddings, res_b.token_embeddings):
            np.testing.assert_allclose(s_tok, b_tok, rtol=1e-5, atol=1e-6)

        # 2. Verify attached Document, Sentence, and Token embeddings match
        np.testing.assert_allclose(doc_s.text.embedding, doc_b.text.embedding, rtol=1e-5, atol=1e-6)
        for sent_s, sent_b in zip(doc_s.text.sentences, doc_b.text.sentences):
            np.testing.assert_allclose(sent_s.embedding, sent_b.embedding, rtol=1e-5, atol=1e-6)
        for tok_s, tok_b in zip(doc_s.text.tokens, doc_b.text.tokens):
            np.testing.assert_allclose(tok_s.embedding, tok_b.embedding, rtol=1e-5, atol=1e-6)
