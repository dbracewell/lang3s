import sys
from collections.abc import Callable
from pathlib import Path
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


@pytest.fixture(scope="session")
def use_tiny_models(make_encoder: Callable[[int], tuple[Any, Any]]) -> Callable[[pytest.MonkeyPatch, Path], None]:
    """Return a function that makes ``root_dir`` the storage root, with a tiny embedding model in it (story 200).

    The embedder and the heavy tagger are singletons. They are built again from ``root_dir``, on the CPU, and undoing
    the ``MonkeyPatch`` brings back the previous ones.
    """
    import torch

    from lang3s.core import config
    from lang3s.nlp.embedding import Embedder
    from lang3s.nlp.pipeline.heavy_tagger.multi_task_transformer import MultiTaskTransformer
    from lang3s.nlp.pipeline.heavy_tagger.tagger import HeavyTagger
    from lang3s.nlp.pipeline.heavy_tagger.task_registry import TaskRegistry

    def use(monkeypatch: pytest.MonkeyPatch, root_dir: Path) -> None:
        monkeypatch.setattr(config, "root_dir", root_dir)
        for name in ("embedder_inference_device", "tagger_inference_device", "training_device"):
            monkeypatch.setattr(config, name, "cpu")
        monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
        monkeypatch.setattr(torch.backends.mps, "is_available", lambda: False)
        for singleton in (Embedder, HeavyTagger, MultiTaskTransformer, TaskRegistry):
            monkeypatch.setattr(singleton, "_instance", None)
        directory = config.models_dir / "embedding"
        if directory.exists():
            return
        for part in make_encoder(0):
            part.save_pretrained(directory)
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(0)
            torch.save(torch.nn.Linear(768, 384).state_dict(), directory / "nli_compressed.pt")

    return use


@pytest.fixture(scope="session")
def whitespace_nlp() -> Callable[[str, list[Any]], None]:
    """Return a stand-in for ``core_nlp``: tokens are split at whitespace, and a "." ends a sentence (story 200)."""
    from lang3s.nlp.schema import AnnotationTypes, Metadata

    def parse(language: str, documents: list[Any]) -> None:
        for document in documents:
            content = document.text.content
            offset = 0
            sentences: list[list[tuple[str, int]]] = [[]]
            for word in content.split():
                offset = content.index(word, offset)
                sentences[-1].append((word, offset))
                offset += len(word)
                if word == ".":
                    sentences.append([])
            start = 0
            for index, sentence in enumerate(filter(None, sentences)):
                document.text.add_annotation(
                    content=" ".join(word for word, _ in sentence),
                    start=start,
                    end=start + len(sentence),
                    sentence_index=index,
                    type_=AnnotationTypes.SENTENCE,
                    value="sentence",
                    source="core",
                    metadata_json={Metadata.WEIGHT.value: 1},
                )
                for word, char in sentence:
                    document.text.add_annotation(
                        content=word,
                        start=start,
                        end=start + 1,
                        sentence_index=index,
                        type_=AnnotationTypes.TOKEN,
                        value="NOUN",
                        source="core",
                        metadata_json={Metadata.START_CHAR: char, Metadata.END_CHAR: char + len(word)},
                    )
                    start += 1

    return parse
