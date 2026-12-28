"""Score two embedding model directories and the teacher side by side.

Run ``python -m lang3s.training embedding-compare MODEL_A MODEL_B``. It prints how well each one's similarities agree
with human ratings of sentence pairs, and how many pairs are above each configured topic threshold. It only reads.
"""

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, cast

import click
import numpy as np
import torch
from scipy.stats import spearmanr
from transformers import AutoTokenizer

from lang3s.core import config as settings
from lang3s.nlp.embedding import Lang3sEmbeddingModel
from lang3s.training.embedding.build_data import (
    TEACHER_NAME,
    Embed,
    Row,
    batched_embed,
    load_teacher,
    mean_pool,
    pick_device,
)

logger = logging.getLogger(__name__)

BATCH_SIZE = 64
MODEL_FILES = ("config.json", "model.safetensors", "nli_compressed.pt", "tokenizer_config.json")
THRESHOLDS = (
    "topic_model_similarity_threshold",
    "topic_model_fixed_similarity_threshold",
    "topic_model_merge_similarity_threshold",
    "topic_model_merge_fixed_similarity_threshold",
)


class TestSet(NamedTuple):
    dataset: str
    config: str | None
    revision: str
    split: str


STS17 = "mteb/sts17-crosslingual-sts"
STS17_REVISION = "bb1de64ee6fd9ccd66e0bdbadcafe990f652d887"

# For scoring only. Never train on these: the scores would no longer say how good a model is on new text.
TEST_SETS = {
    "English": TestSet("mteb/stsbenchmark-sts", None, "96943a16ea6a35129e253c659081cb59daf81b30", "test"),
    "Spanish": TestSet(STS17, "es-es", STS17_REVISION, "test"),
    "Japanese": TestSet("mteb/JSTS", None, "b3d3097f7faa8c66151fa22c1320aec10671804f", "validation"),
    "English-Spanish": TestSet(STS17, "es-en", STS17_REVISION, "test"),
}


def load_pairs(dataset: str, config: str | None, revision: str, split: str) -> Sequence[Row]:
    """Sentence pairs with a human ``score``."""
    from datasets import load_dataset

    return cast(Sequence[Row], load_dataset(dataset, config, revision=revision, split=split))


def load_model(directory: Path) -> Embed:
    """Load a model directory and return a function from texts to compressed vectors, one row per text."""
    device = pick_device()
    tokenizer = AutoTokenizer.from_pretrained(directory)
    model = Lang3sEmbeddingModel(directory).to(device).eval()

    def encode(batch: Any) -> torch.Tensor:
        hidden = model(batch["input_ids"], batch["attention_mask"])["semantic_head"]
        return model.compression(mean_pool(hidden, batch["attention_mask"]))

    return batched_embed(tokenizer, encode, device, BATCH_SIZE, tokenizer.model_max_length)


def similarities(embed: Embed, test_sets: Mapping[str, Sequence[Row]]) -> dict[str, np.ndarray]:
    """The cosine similarity of every pair, by test set."""
    result: dict[str, np.ndarray] = {}
    for label, pairs in test_sets.items():
        left, right = (embed([pair[side] for pair in pairs]) for side in ("sentence1", "sentence2"))
        norms = np.linalg.norm(left, axis=1) * np.linalg.norm(right, axis=1)
        result[label] = (left * right).sum(axis=1) / norms
    return result


def print_table(names: Sequence[str], rows: Mapping[str, Sequence[str]]) -> None:
    label_width = max(map(len, rows))
    for label, cells in {"": names, **rows}.items():
        click.echo(label.ljust(label_width) + "".join(cell.rjust(9) for cell in cells))


@click.command("embedding-compare")
@click.argument("model_a", type=click.Path(path_type=Path, exists=True, file_okay=False))
@click.argument("model_b", type=click.Path(path_type=Path, exists=True, file_okay=False))
def embedding_compare_cli(model_a: Path, model_b: Path) -> None:
    """Score the model directories MODEL_A and MODEL_B and the teacher on sentence similarity."""
    for directory in (model_a, model_b):
        missing = [name for name in MODEL_FILES if not (directory / name).is_file()]
        if missing:
            raise click.ClickException(f"Not a model directory: {directory} has no {', '.join(missing)}")
    try:
        test_sets = {label: load_pairs(*test_set) for label, test_set in TEST_SETS.items()}
        # Each model is released before the next one is loaded.
        by_model = [similarities(load_model(directory), test_sets) for directory in (model_a, model_b)]
        by_model.append(similarities(load_teacher(BATCH_SIZE), test_sets))
    except Exception as error:
        logger.exception("Comparing the embedding models failed")
        raise click.ClickException(f"Could not compare the models: {type(error).__name__}") from error

    names = ("A", "B", "Teacher")
    for name, origin in zip(names, (model_a, model_b, TEACHER_NAME)):
        click.echo(f"{name}: {origin}")

    click.echo("\nSpearman correlation (x 100) with human ratings:")
    scores: dict[str, list[str]] = {}
    for label, pairs in test_sets.items():
        human = [pair["score"] for pair in pairs]
        scores[label] = [f"{100 * float(spearmanr(values[label], human)[0]):.1f}" for values in by_model]
    print_table(names, scores)

    click.echo("\nShare of all pairs above each configured topic threshold:")
    all_pairs = [np.concatenate(list(values.values())) for values in by_model]
    shares: dict[str, list[str]] = {}
    for name in THRESHOLDS:
        threshold = getattr(settings, name)
        shares[f"{name} {threshold}"] = [f"{np.mean(values > threshold):.1%}" for values in all_pairs]
    print_table(names, shares)
