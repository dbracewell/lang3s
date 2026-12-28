"""Loading the embedding model directory, and the embeddings it produces (story 196).

The model directory is a tiny randomly initialised XLM-RoBERTa with a character-level tokenizer, so nothing is
downloaded. The hidden size stays at the real 768 because ``Embedder`` sizes its arrays from the config.
"""

from pathlib import Path

import numpy as np
import pytest
import torch
from tokenizers import Tokenizer, models, pre_tokenizers, processors
from transformers import AutoModel, AutoTokenizer, PreTrainedTokenizerFast, XLMRobertaConfig, XLMRobertaModel

from lang3s.core import config
from lang3s.nlp.embedding import Embedder

MAX_LENGTH = 24
STRIDE = 8  # Embedder uses min(32, max_length // 3)
SPECIAL_TOKENS = ["<s>", "<pad>", "</s>", "<unk>"]
LETTERS = "abcdefghijklmnopqrstuvwxyz"

SHORT_TEXT = "the cat sat"
LONG_TEXT = "a quick brown fox jumps over the lazy dog while seven wizards mix a potion"


def _save_tokenizer(model_dir: Path) -> None:
    """Every letter is one subword, so each word of several letters has several subwords."""
    pieces = [*SPECIAL_TOKENS, *LETTERS, *(f"##{letter}" for letter in LETTERS)]
    vocab = {piece: index for index, piece in enumerate(pieces)}
    tokenizer = Tokenizer(models.WordPiece(vocab, unk_token="<unk>"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()  # pyright: ignore[reportAttributeAccessIssue]
    tokenizer.post_processor = processors.TemplateProcessing(  # pyright: ignore[reportAttributeAccessIssue]
        single="<s> $A </s>",
        special_tokens=[("<s>", vocab["<s>"]), ("</s>", vocab["</s>"])],
    )
    PreTrainedTokenizerFast(
        tokenizer_object=tokenizer,
        bos_token="<s>",
        pad_token="<pad>",
        eos_token="</s>",
        unk_token="<unk>",
        model_max_length=MAX_LENGTH,
        model_input_names=["input_ids", "attention_mask"],
    ).save_pretrained(model_dir)


@pytest.fixture
def model_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A complete model directory that ``Embedder()`` will load, with the singleton reset for this test only."""
    monkeypatch.setattr(config, "root_dir", tmp_path)
    monkeypatch.setattr(config, "embedder_inference_device", "cpu")
    monkeypatch.setattr(Embedder, "_instance", None)

    directory = config.models_dir / "embedding"
    directory.mkdir(parents=True)
    _save_tokenizer(directory)
    with torch.random.fork_rng(devices=[]):
        torch.manual_seed(196)
        # Eight layers: the top two are the semantic head, leaving more than the five that token embeddings average.
        encoder = XLMRobertaModel(
            XLMRobertaConfig(
                vocab_size=len(SPECIAL_TOKENS) + 2 * len(LETTERS),
                hidden_size=config.token_embedding_dimension,
                num_hidden_layers=8,
                num_attention_heads=4,
                intermediate_size=32,
                max_position_embeddings=MAX_LENGTH + 2,
                type_vocab_size=1,
                pad_token_id=1,
            )
        )
        compression = torch.nn.Linear(config.token_embedding_dimension, config.semantic_embedding_dimension)
    encoder.save_pretrained(directory)
    torch.save(compression.state_dict(), directory / "nli_compressed.pt")
    return directory


def _saved_compression(model_dir: Path) -> torch.nn.Linear:
    linear = torch.nn.Linear(config.token_embedding_dimension, config.semantic_embedding_dimension)
    linear.load_state_dict(torch.load(model_dir / "nli_compressed.pt", weights_only=True))
    return linear


def test_loads_saved_compression_weights_without_a_warning(model_dir: Path, capsys: pytest.CaptureFixture[str]):
    embedder = Embedder()

    stderr = capsys.readouterr().err.lower()
    assert "warning" not in stderr
    assert "random weights" not in stderr

    output = embedder.model(input_ids=torch.tensor([[0, 4, 2]]), attention_mask=torch.ones(1, 3, dtype=torch.long))
    saved = _saved_compression(model_dir)
    assert torch.equal(output["compressor"].weight, saved.weight)
    assert torch.equal(output["compressor"].bias, saved.bias)


def test_missing_compression_file_fails_and_names_the_file(model_dir: Path):
    (model_dir / "nli_compressed.pt").unlink()

    with pytest.raises(FileNotFoundError, match=r"nli_compressed\.pt"):
        Embedder()


def test_leftover_search_files_are_not_read(model_dir: Path):
    for name in ("search_layers.pt", "search_compressed.pt"):
        (model_dir / name).write_bytes(b"not a torch checkpoint")

    result = Embedder()([SHORT_TEXT])

    assert np.any(result.sentence_embeddings[0])


def _unit(vectors: torch.Tensor) -> torch.Tensor:
    return vectors / vectors.norm(dim=-1, keepdim=True)


@torch.no_grad()
def _expected_embeddings(model_dir: Path, text: str) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, int]:
    """Sentence, word and token embeddings from the plain transformers model, and the number of chunks."""
    encoder = AutoModel.from_pretrained(model_dir).eval()
    compress = _saved_compression(model_dir)
    encoding = AutoTokenizer.from_pretrained(model_dir)(text)
    ids = torch.tensor(encoding["input_ids"])

    starts = [0]
    while starts[-1] + MAX_LENGTH < len(ids):
        starts.append(starts[-1] + MAX_LENGTH - STRIDE)

    token_sum = torch.zeros(len(ids), config.token_embedding_dimension)
    top_sum = torch.zeros_like(token_sum)
    times_covered = torch.zeros(len(ids), 1)
    chunk_sentences: list[torch.Tensor] = []
    for start in starts:
        window = slice(start, start + MAX_LENGTH)
        # hidden_states[0] is the embedding layer, so hidden_states[n] is the output of layer n.
        layers = encoder(input_ids=ids[None, window], output_hidden_states=True).hidden_states
        top = layers[-1][0]
        chunk_sentences.append(_unit(compress(top.mean(dim=0))))
        token_sum[window] += torch.stack(layers[-7:-2]).mean(dim=0)[0]
        top_sum[window] += top
        times_covered[window] += 1

    word_ids = encoding.word_ids()
    first_subwords = [word_ids.index(word) for word in range(len(text.split()))]
    sentence = _unit(torch.stack(chunk_sentences).mean(dim=0))
    words = _unit(compress((top_sum / times_covered)[first_subwords]))
    return sentence, words, token_sum / times_covered, len(starts)


def test_embeddings_match_the_plain_transformers_model(model_dir: Path):
    # One call with both texts, so the short one is also padded.
    result = Embedder()([SHORT_TEXT, LONG_TEXT])

    chunk_counts: list[int] = []
    for index, text in enumerate([SHORT_TEXT, LONG_TEXT]):
        sentence, words, tokens, chunk_count = _expected_embeddings(model_dir, text)
        chunk_counts.append(chunk_count)
        np.testing.assert_allclose(result.sentence_embeddings[index], sentence.numpy(), atol=1e-5)
        np.testing.assert_allclose(result.word_embeddings[index], words.numpy(), atol=1e-5)
        np.testing.assert_allclose(result.token_embeddings[index], tokens.numpy(), atol=1e-5)

    assert chunk_counts[0] == 1
    assert chunk_counts[1] > 2, "precondition: the long text must span several overlapping chunks"
