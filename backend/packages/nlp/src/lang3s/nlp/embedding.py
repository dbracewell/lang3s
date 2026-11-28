"""Multi-objective neural text embedding model and chunked sequence encoder.

Provides tokenization, chunking with sliding window stride, subword aggregation,
word-level pooling, and task-specific projection heads (NLI and Search semantic
spaces). Produces aligned token, word, and sentence embeddings for downstream
NER, coreference, and multitask tagging.
"""

import copy
import math
import os
import sys
from dataclasses import dataclass
from typing import (
    Literal,
    NamedTuple,
    Optional,
)

import numpy as np
import torch
import torch.nn as nn
from numpy.typing import NDArray
from transformers import AutoConfig, AutoModel, AutoTokenizer

from lang3s.core import config
from lang3s.core.extra.typing import SingletonMeta
from lang3s.ml.extra.math import normalize

embedding_dtype = np.float32


# Note: This model works around an MPS bug which tries to optimize the ops in
# the AutoModel, but has instability.

TASK_MODELS = {
    "nli": {"compression": "nli_compressed.pt"},
    "search": {"layers": "search_layers.pt", "compression": "search_compressed.pt"},
}


class Lang3sMultiObjectiveEmbeddingModel(nn.Module):
    """Transformer with a shared encoder and task-specific semantic heads."""

    def __init__(
        self,
        base_model_name: str | os.PathLike,
        unfreeze_last_n: int = 2,
    ) -> None:
        """Initialize the shared trunk encoder and task-specific upper layers.

        Args:
            base_model_name: HuggingFace model repo ID or directory containing weights.
            unfreeze_last_n: Number of upper encoder layers allocated to task-specific heads.
        """
        super().__init__()
        config = AutoConfig.from_pretrained(base_model_name)
        total_layers = config.num_hidden_layers
        full_model = AutoModel.from_pretrained(
            base_model_name,
            torch_dtype=torch.float32,
        )

        split_layer = total_layers - unfreeze_last_n
        self.embeddings = full_model.embeddings
        self.shared_encoder = nn.ModuleList(full_model.encoder.layer[:split_layer])

        self.tasks = nn.ModuleDict(
            {
                "nli": nn.ModuleDict(
                    {
                        "layers": nn.ModuleList(full_model.encoder.layer[split_layer:]),
                        "compression": nn.Linear(config.hidden_size, 384),
                    }
                ),
                "search": nn.ModuleDict(
                    {
                        "layers": copy.deepcopy(nn.ModuleList(full_model.encoder.layer[split_layer:])),
                        "compression": nn.Linear(config.hidden_size, 384),
                    }
                ),
            }
        )
        for task, layer2model in TASK_MODELS.items():
            for key, value in layer2model.items():
                model_file = os.path.join(base_model_name, value)
                if os.path.exists(model_file):
                    self.tasks[task][key].load_state_dict(torch.load(model_file, map_location="cpu", weights_only=True))  # type:ignore
                else:
                    print(
                        f"Warning could not find {key} layer for {task}, using random weights",
                        file=sys.stderr,
                        flush=True,
                    )

    def forward_trunk(self, input_ids, attention_mask):
        """Runs the shared bottom layers"""
        hidden_states = []

        x = self.embeddings(input_ids)

        extended_mask = attention_mask[:, None, None, :]
        dtype = x.dtype
        extended_mask = extended_mask.to(dtype=dtype)
        min_val = torch.finfo(dtype).min
        extended_mask = (1.0 - extended_mask) * min_val

        for layer in self.shared_encoder:
            x = layer(x, extended_mask)
            hidden_states.append(x)
        return hidden_states, extended_mask

    def forward(self, input_ids, attention_mask, task="nli"):
        """Run the shared encoder and the selected task head."""
        lower_states, mask = self.forward_trunk(input_ids, attention_mask)

        layers = self.tasks[task]["layers"]  # type:ignore
        compressor = self.tasks[task]["compression"]  # type:ignore

        hidden_state = lower_states[-1].contiguous()
        for layer in layers:
            hidden_state = layer(hidden_state, mask)

        return {
            "hidden_states": lower_states,
            "semantic_head": hidden_state,
            "compressor": compressor,
        }


class Chunk(NamedTuple):
    """Tokenized slice of a sentence and its original offsets."""

    input_ids: list[torch.Tensor]
    attention_mask: list[torch.Tensor]
    word_ids: list[int]
    sentence_index: int
    start: int
    end: int


@dataclass
class SentenceTokenMapping:
    """Map a sentence’s token positions to original word indices."""

    token_count: int
    word_ids: list[int | None]


class ChunkResult(NamedTuple):
    """Tokenized chunks and their sentence mappings."""

    chunks: list[Chunk]
    mapping: list[SentenceTokenMapping]


@dataclass
class EmbeddingResult:
    """Word, sentence, and token embeddings with token-to-word mappings."""

    word_embeddings: list[NDArray[np.floating]]
    sentence_embeddings: list[NDArray[np.floating]]
    token_embeddings: list[NDArray[np.floating]]
    mapping: list[SentenceTokenMapping]

    def batch(self, start, end):
        """Return a slice of all embedding and mapping lists."""
        return EmbeddingResult(
            word_embeddings=self.word_embeddings[start:end],
            sentence_embeddings=self.sentence_embeddings[start:end],
            token_embeddings=self.token_embeddings[start:end],
            mapping=self.mapping[start:end],
        )

    def padded_token_embeddings_with_mask(
        self,
    ) -> tuple[NDArray[np.floating], NDArray[np.bool_]]:
        """Pad token embeddings to the longest sequence and return a validity mask."""
        token_embeddings = self.token_embeddings
        if not token_embeddings:
            return np.zeros((0, 0, 0), dtype=embedding_dtype), np.zeros((0, 0), dtype=np.bool_)

        B = len(token_embeddings)
        T_lengths = [arr.shape[0] for arr in token_embeddings]  # original subword lengths
        max_T = max(T_lengths)
        H = token_embeddings[0].shape[1]

        hidden = np.zeros((B, max_T, H))
        mask = np.full((B, max_T), False, dtype=np.bool_)
        for b, arr in enumerate(token_embeddings):
            t = arr.shape[0]
            hidden[b, :t] = arr
            mask[b, :t] = True

        return hidden, mask


def _aggregate_hidden_states(
    hidden_states: list[NDArray[np.floating]],
    lengths: list[int],
) -> list[np.ndarray]:
    """
    Aggregate last N hidden layers into a single token representation.
    Returns [chunk_len, hidden_size] for each chunk  numpy arrays on CPU.
    """
    last_hidden = np.mean(hidden_states, axis=0)
    out: list[np.ndarray] = []
    for j, length in enumerate(lengths):
        arr = last_hidden[j, :length, :].copy()
        out.append(arr)
    return out


def _token_to_word(
    token_emb: np.ndarray,  # [num_tokens, hidden]
    word_ids: list[Optional[int]],
    hidden_size: int,
    mode: Literal["first", "mean"],
) -> np.ndarray:
    """Pool subword token embeddings into word-level representations.

    Args:
        token_emb: 2D array of subword embeddings `[num_tokens, hidden]`.
        word_ids: Word index per subword (None for special tokens).
        hidden_size: Feature dimension.
        mode: Pooling method ('first' subword or 'mean' across subwords).

    Returns:
        2D array of pooled word representations `[num_words, hidden_size]`.
    """
    num_tokens = token_emb.shape[0]
    if num_tokens == 0:
        return np.zeros((0, hidden_size), dtype=embedding_dtype)

    assert len(word_ids) == num_tokens, f"token_to_word: word_ids length {len(word_ids)} != num_tokens {num_tokens}"

    valid_word_ids = [w for w in word_ids if w is not None]
    if not valid_word_ids:
        return np.zeros((0, hidden_size), dtype=embedding_dtype)

    num_words = max(valid_word_ids) + 1
    word_arr = np.zeros((num_words, hidden_size), dtype=embedding_dtype)

    if mode == "first":
        seen = [False] * num_words
        for tok_idx, w in enumerate(word_ids):
            if w is None:
                continue
            if not seen[w]:
                word_arr[w] = token_emb[tok_idx]
                seen[w] = True

    else:
        accumulator: list[list[np.ndarray]] = [[] for _ in range(num_words)]
        for tok_idx, w in enumerate(word_ids):
            if w is None:
                continue
            accumulator[w].append(token_emb[tok_idx])

        for w in range(num_words):
            if not accumulator[w]:
                continue
            embs = np.stack(accumulator[w], axis=0).astype(embedding_dtype, copy=False)
            word_arr[w] = embs.mean(axis=0)

    return word_arr


class Embedder(metaclass=SingletonMeta):
    """Tokenize, chunk, and embed sentences using the configured model."""

    def __init__(
        self,
    ) -> None:
        self.tokenizer = AutoTokenizer.from_pretrained(config.models_dir / "embedding")
        self.model = Lang3sMultiObjectiveEmbeddingModel(config.models_dir / "embedding")
        self.model.eval()
        self._device = "cpu"
        for p in self.model.parameters():
            p.requires_grad = False

        self.max_length: int = self.tokenizer.model_max_length
        self.stride: int = min(32, math.floor(self.max_length / 3))

    def __call__(
        self,
        texts: list[str] | list[list[str]],
        is_split_into_words: bool = False,
        batch_size: Optional[int] = None,
        task: Literal["nli", "search"] = "nli",
    ) -> EmbeddingResult:
        if config.embedder_inference_device != self._device:
            self._device = config.embedder_inference_device
            self.model.to(self._device)
        if not texts:
            return EmbeddingResult(
                word_embeddings=[],
                sentence_embeddings=[],
                token_embeddings=[],
                mapping=[],
            )

        if task == "search":
            if isinstance(texts[0], list):
                texts = [[t.lower() for t in text] for text in texts]
            else:
                texts = [t.lower() for t in texts]  # type: ignore

        chunk_result = self._chunk(
            texts,
            is_split_into_words=is_split_into_words,
        )
        return self._encode(chunk_result, batch_size=batch_size, task=task)

    def _chunk(
        self,
        texts: list[str] | list[list[str]],
        is_split_into_words: bool = False,
    ) -> ChunkResult:
        if not texts:
            return ChunkResult([], [])

        encodings = self.tokenizer(
            texts,
            truncation=False,
            padding=False,
            return_offsets_mapping=False,
            return_attention_mask=True,
            is_split_into_words=is_split_into_words,
        )

        all_chunks: list[Chunk] = []
        token_word_mapping: list[SentenceTokenMapping] = []

        # Ensure we always have list-of-sequences
        if isinstance(encodings["input_ids"][0], int):
            encodings["input_ids"] = [encodings["input_ids"]]
            encodings["attention_mask"] = [encodings["attention_mask"]]

        num_sentences = len(encodings["input_ids"])

        for sentence_index in range(num_sentences):
            input_ids = encodings["input_ids"][sentence_index]
            attn = encodings["attention_mask"][sentence_index]

            if hasattr(encodings, "encodings"):
                word_ids_for_encoding = encodings.encodings[sentence_index].word_ids
            else:
                raise RuntimeError("Unable to obtain word_ids from tokenizer")

            word_ids_for_encoding = list(word_ids_for_encoding)
            assert len(word_ids_for_encoding) == len(input_ids), (
                f"word_ids and input_ids length mismatch: {len(word_ids_for_encoding)} vs {len(input_ids)}"
            )

            token_word_mapping.append(
                SentenceTokenMapping(
                    token_count=len(input_ids),
                    word_ids=word_ids_for_encoding,
                )
            )

            start = 0
            while start < len(input_ids):
                end = min(start + self.max_length, len(input_ids))
                all_chunks.append(
                    Chunk(
                        input_ids=input_ids[start:end],
                        attention_mask=attn[start:end],
                        sentence_index=sentence_index,
                        word_ids=word_ids_for_encoding[start:end],
                        start=start,
                        end=end,
                    )
                )
                if end == len(input_ids):
                    break
                start = end - self.stride if self.stride > 0 else end

        return ChunkResult(chunks=all_chunks, mapping=token_word_mapping)

    def _encode(
        self,
        chunk_result: ChunkResult,
        batch_size: Optional[int] = None,
        task: Literal["nli", "search"] = "nli",
    ) -> EmbeddingResult:
        chunks = chunk_result.chunks
        if not chunks:
            return EmbeddingResult(
                word_embeddings=[],
                sentence_embeddings=[],
                token_embeddings=[],
                mapping=chunk_result.mapping,
            )

        bs = batch_size or config.embedder_inference_batch_size

        num_sentences = len(chunk_result.mapping)
        chunk_frozen_tokens: list[np.ndarray] = []  # For NER (Layers 8-10)
        chunk_semantic_tokens: list[np.ndarray] = []  # For Words/Spans (Layer 12)
        final_sentence_embeddings: list[np.ndarray] = [
            np.zeros(config.semantic_embedding_dimension, dtype=embedding_dtype) for _ in range(num_sentences)
        ]
        final_sentence_embeddings_counts: list[int] = [0] * num_sentences

        with torch.inference_mode():
            for i in range(0, len(chunks), bs):
                batch_chunks = chunks[i : i + bs]
                batch_inputs = self._build_batch_inputs(batch_chunks)

                outputs = self.model(**batch_inputs, task=task)

                last_hidden_state = outputs["semantic_head"]

                source_states = outputs["hidden_states"]
                hidden_states = [h.detach().cpu().numpy() for h in source_states[-5:]]

                lengths = [len(c.input_ids) for c in batch_chunks]
                compressor = outputs["compressor"]

                chunk_frozen_tokens.extend(_aggregate_hidden_states(hidden_states, lengths))

                semantic_np = last_hidden_state.detach().cpu().numpy()
                chunk_semantic_tokens.extend(_aggregate_hidden_states([semantic_np], lengths))

                mask = batch_inputs["attention_mask"].unsqueeze(-1).expand(last_hidden_state.size()).float()
                sum_embeddings = torch.sum(last_hidden_state * mask, 1)
                sum_mask = torch.clamp(mask.sum(1), min=1e-9)
                sent_768 = sum_embeddings / sum_mask
                sent_compressed = compressor(sent_768)
                sent_norm = torch.nn.functional.normalize(sent_compressed, p=2, dim=1)

                for c, e in zip(batch_chunks, sent_norm):
                    final_sentence_embeddings[c.sentence_index] += e.detach().cpu().numpy()
                    final_sentence_embeddings_counts[c.sentence_index] += 1

                del (
                    outputs,
                    batch_inputs,
                    last_hidden_state,
                    mask,
                    sum_embeddings,
                )
                del (
                    sent_768,
                    sent_compressed,
                    sent_norm,
                    sum_mask,
                    hidden_states,
                )

        token_embeddings, _ = self._dechunk(
            chunk_result=chunk_result,
            token_embeddings=chunk_frozen_tokens,
            create_word_embeddings=False,
        )

        _, raw_semantic_words = self._dechunk(
            chunk_result=chunk_result,
            token_embeddings=chunk_semantic_tokens,
            create_word_embeddings=True,
        )

        final_word_embeddings: list[np.ndarray] = []

        with torch.inference_mode():
            for doc_words in raw_semantic_words:
                if doc_words.shape[0] == 0:
                    final_word_embeddings.append(
                        np.zeros((0, config.semantic_embedding_dimension)).astype(embedding_dtype)
                    )
                    continue

                words_tensor = torch.from_numpy(doc_words.astype(embedding_dtype)).to(self._device)
                with torch.inference_mode():
                    words_compressed = compressor(words_tensor)  # pyright: ignore[reportPossiblyUnboundVariable]
                words_norm = torch.nn.functional.normalize(words_compressed, p=2, dim=1)
                final_word_embeddings.append(words_norm.detach().cpu().numpy())

        for i in range(len(final_sentence_embeddings)):
            if final_sentence_embeddings_counts[i] > 0:
                final_sentence_embeddings[i] = normalize(
                    final_sentence_embeddings[i] / final_sentence_embeddings_counts[i]
                )

        return EmbeddingResult(
            token_embeddings=token_embeddings,  # 768-d (Frozen, good for NER)
            word_embeddings=final_word_embeddings,  # 368-d (Compressed, good for Spans)
            sentence_embeddings=final_sentence_embeddings,  # 368-d
            mapping=chunk_result.mapping,
        )

    def _build_batch_inputs(self, batch_chunks: list[Chunk]) -> dict[str, torch.Tensor]:
        padded = self.tokenizer.pad(
            {
                "input_ids": [c.input_ids for c in batch_chunks],
                "attention_mask": [c.attention_mask for c in batch_chunks],
            },
            return_tensors="pt",
        )
        return {k: v.to(self._device) for k, v in padded.items()}

    def _dechunk(
        self,
        chunk_result: ChunkResult,
        token_embeddings: list[np.ndarray],
        create_word_embeddings=False,
    ) -> tuple[list[NDArray[np.floating]], list[NDArray[np.floating]]]:
        if not token_embeddings:
            return [], []

        token_embeddings_per_doc = []
        orig_token_maps: list[list[Optional[int]]] = []
        for mapping in chunk_result.mapping:
            token_embeddings_per_doc.append(
                np.zeros(
                    (mapping.token_count, config.token_embedding_dimension),
                    dtype=embedding_dtype,
                )
            )
            orig_token_maps.append(mapping.word_ids)

        mappings = chunk_result.mapping
        counts = [np.zeros(mapping.token_count, dtype=np.int16) for mapping in mappings]

        for chunk_meta, chunk_emb in zip(chunk_result.chunks, token_embeddings):
            doc_idx = chunk_meta.sentence_index
            start = chunk_meta.start
            end = start + len(chunk_meta.input_ids)
            token_embeddings_per_doc[doc_idx][start:end] += chunk_emb.astype(embedding_dtype)
            counts[doc_idx][start:end] += 1

        for doc_idx in range(len(token_embeddings_per_doc)):
            # Avoid division by zero
            view_counts = counts[doc_idx][:, np.newaxis]
            view_counts[view_counts == 0] = 1
            token_embeddings_per_doc[doc_idx] /= view_counts

        del counts

        if not create_word_embeddings:
            return token_embeddings_per_doc, []

        word_embeddings_per_doc: list[np.ndarray] = []
        for doc_idx, token_emb in enumerate(token_embeddings_per_doc):
            word_ids = orig_token_maps[doc_idx]
            if len(word_ids) == 0 or token_emb.shape[0] == 0:
                word_embeddings_per_doc.append(np.zeros((0, config.token_embedding_dimension)).astype(embedding_dtype))
                continue

            assert len(word_ids) == token_emb.shape[0], (
                f"word_ids length does not match num tokens after merge: {len(word_ids)} vs {token_emb.shape[0]}"
            )

            word_arr = _token_to_word(
                token_emb,
                word_ids,
                hidden_size=config.token_embedding_dimension,
                mode="first",
            )
            word_embeddings_per_doc.append(word_arr.astype(embedding_dtype))

        return (
            token_embeddings_per_doc,
            word_embeddings_per_doc,
        )
