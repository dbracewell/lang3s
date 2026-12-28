import sys
from collections.abc import Callable
from typing import Any

import pytest


def pytest_collectstart(collector: pytest.Collector) -> None:
    # Every backend package has a tests/test_imports.py (story 001). The tests folders are rootless, so pytest's
    # default prepend import mode imports each one as the top-level module ``test_imports``. Drop the previous
    # package's copy from sys.modules right before this one is imported so collection doesn't hit a mismatch.
    if isinstance(collector, pytest.Module) and collector.path.name == "test_imports.py":
        sys.modules.pop("test_imports", None)


@pytest.fixture(scope="session")
def make_encoder() -> Callable[[int], tuple[Any, Any]]:
    """Return a function from a seed to a letter-level tokenizer and a tiny random XLM-RoBERTa (story 198).

    It has four layers: the top two are the trained ones. The width stays at the real 768 that ``Embedder`` expects.
    """
    import torch
    from tokenizers import Tokenizer, models, pre_tokenizers, processors
    from transformers import PreTrainedTokenizerFast, XLMRobertaConfig, XLMRobertaModel

    max_length = 64
    letters = "abcdefghijklmnopqrstuvwxyz"
    pieces = ["<s>", "<pad>", "</s>", "<unk>", *letters, *(f"##{letter}" for letter in letters)]
    vocab = {piece: index for index, piece in enumerate(pieces)}

    def make(seed: int) -> tuple[Any, Any]:
        backend = Tokenizer(models.WordPiece(vocab, unk_token="<unk>"))
        backend.pre_tokenizer = pre_tokenizers.Whitespace()  # pyright: ignore[reportAttributeAccessIssue]
        backend.post_processor = processors.TemplateProcessing(  # pyright: ignore[reportAttributeAccessIssue]
            single="<s> $A </s>", special_tokens=[("<s>", vocab["<s>"]), ("</s>", vocab["</s>"])]
        )
        tokenizer = PreTrainedTokenizerFast(
            tokenizer_object=backend,
            bos_token="<s>",
            pad_token="<pad>",
            eos_token="</s>",
            unk_token="<unk>",
            model_max_length=max_length,
            model_input_names=["input_ids", "attention_mask"],
        )
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(seed)
            model = XLMRobertaModel(
                XLMRobertaConfig(
                    vocab_size=len(vocab),
                    hidden_size=768,
                    num_hidden_layers=4,
                    num_attention_heads=4,
                    intermediate_size=32,
                    max_position_embeddings=max_length + 2,
                    type_vocab_size=1,
                    pad_token_id=vocab["<pad>"],
                )
            )
        return tokenizer, model

    return make
