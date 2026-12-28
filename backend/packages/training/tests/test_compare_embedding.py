"""Story 198: ``embedding-compare`` scores two model directories and the teacher side by side.

Everything runs offline on the CPU through the ``lang3s.training`` CLI. ``load_pairs`` and ``load_teacher`` (the only
functions that download) are replaced on the module. The expected values come from the real ``Embedder``.
"""

import importlib
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import pytest
import torch
from click.testing import CliRunner

from lang3s.core import config
from lang3s.nlp.embedding import Embedder
from lang3s.training.__main__ import cli

type MakeEncoder = Callable[[int], tuple[Any, Any]]
type Embed = Callable[[Sequence[str]], np.ndarray]

# The sets differ in size, so the average of their shares is not the share over all pairs.
PAIRS_PER_SET = {"English": 12, "Spanish": 16, "Japanese": 20, "English-Spanish": 32}
THRESHOLDS = {
    "topic_model_similarity_threshold": 0.81,
    "topic_model_fixed_similarity_threshold": 0.86,
    "topic_model_merge_similarity_threshold": 0.91,
    "topic_model_merge_fixed_similarity_threshold": 0.96,
}


def make_pairs() -> dict[str, list[dict[str, Any]]]:
    """Pairs of 1 to 10 words, so a batch is padded, with human scores that contain ties."""
    rng = np.random.default_rng(198)

    def sentence() -> str:
        letters = list("abcdefghijklmnopqrstuvwxyz"[rng.integers(0, 20) :][:6])
        return " ".join("".join(rng.choice(letters, 4)) for _ in range(rng.integers(1, 11)))

    return {
        label: [
            {"sentence1": sentence(), "sentence2": sentence(), "score": float(rng.integers(0, 6))} for _ in range(count)
        ]
        for label, count in PAIRS_PER_SET.items()
    }


def teacher_vectors(texts: Sequence[str]) -> np.ndarray:
    """Letter counts: like the real teacher's vectors they are not of unit length."""
    return np.array([[text.count(letter) for letter in "abcdefghijklmnopqrstuvwxyz"] for text in texts], np.float32)


def similarities(embed: Embed, pairs: Sequence[dict[str, Any]]) -> np.ndarray:
    left, right = (embed([pair[side] for pair in pairs]) for side in ("sentence1", "sentence2"))
    return (left * right).sum(axis=1) / np.linalg.norm(left, axis=1) / np.linalg.norm(right, axis=1)


def spearman(first: np.ndarray, second: np.ndarray) -> float:
    """The correlation of the ranks, where equal values share their average rank."""
    ranks = [(values[:, None] > values).sum(1) + (values[:, None] == values).sum(1) / 2 for values in (first, second)]
    return float(np.corrcoef(*ranks)[0, 1])


def read_files(directory: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in directory.rglob("*") if path.is_file()}


class Comparison(NamedTuple):
    rows: dict[str, list[str]]
    pairs: dict[str, list[dict[str, Any]]]
    similarities: list[dict[str, np.ndarray]]
    """For model A, model B and the teacher: the similarity of each pair, by test set."""


@pytest.fixture
def comparison(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, make_encoder: MakeEncoder) -> Comparison:
    """The printed table rows by their first word, and the similarities that they must be based on."""
    module = importlib.import_module("lang3s.training.embedding.compare")
    pairs = make_pairs()
    monkeypatch.setattr(config, "embedder_inference_device", "cpu")
    for name, value in THRESHOLDS.items():
        monkeypatch.setattr(config, name, value)

    model_dirs: list[Path] = []
    expected: list[dict[str, np.ndarray]] = []
    for seed, name in enumerate(("a", "b")):
        monkeypatch.setattr(config, "root_dir", tmp_path / name)
        monkeypatch.setattr(Embedder, "_instance", None)
        directory = config.models_dir / "embedding"
        for part in make_encoder(seed):
            part.save_pretrained(directory)
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(seed)
            compression = torch.nn.Linear(768, 384)
        # A random bias would make all sentences more alike.
        torch.nn.init.zeros_(compression.bias)
        torch.save(compression.state_dict(), directory / "nli_compressed.pt")
        embedder = Embedder()

        def embed(texts: Sequence[str], embedder: Embedder = embedder) -> np.ndarray:
            return np.stack(embedder(list(texts)).sentence_embeddings)

        model_dirs.append(directory)
        expected.append({label: similarities(embed, rows) for label, rows in pairs.items()})
    expected.append({label: similarities(teacher_vectors, rows) for label, rows in pairs.items()})
    monkeypatch.setattr(Embedder, "_instance", None)

    # Test sets are loaded in the order of the table.
    labels = iter(pairs)
    loaded: dict[tuple[str, str | None, str], str] = {}

    def load_pairs(dataset: str, config: str | None, revision: str, split: str) -> list[dict[str, Any]]:
        key = (dataset, config, split)
        if key not in loaded:
            loaded[key] = next(labels)
        return pairs[loaded[key]]

    monkeypatch.setattr(module, "load_pairs", load_pairs)
    monkeypatch.setattr(module, "load_teacher", lambda batch_size: teacher_vectors)
    monkeypatch.setattr(module, "pick_device", lambda: "cpu")
    before = read_files(tmp_path)

    result = CliRunner().invoke(cli, ["embedding-compare", *map(str, model_dirs)])

    assert result.exit_code == 0, result.output
    assert read_files(tmp_path) == before, "comparing changed a model directory"
    # Loading a model draws a progress bar on stderr.
    rows = {words[0]: words[1:] for line in result.stdout.splitlines() if (words := line.split())}
    return Comparison(rows, pairs, expected)


def test_scores_both_models_and_the_teacher_on_every_test_set(comparison: Comparison) -> None:
    for label, pairs in comparison.pairs.items():
        human = np.array([pair["score"] for pair in pairs])
        expected = [100 * spearman(by_set[label], human) for by_set in comparison.similarities]

        printed = comparison.rows[label]
        assert all(re.fullmatch(r"-?\d+\.\d", score) for score in printed), printed
        assert [float(score) for score in printed] == pytest.approx(expected, abs=0.051), label


def test_prints_the_share_of_pairs_above_each_topic_threshold(comparison: Comparison) -> None:
    for name, threshold in THRESHOLDS.items():
        expected = [
            100 * float(np.mean(np.concatenate(list(by_set.values())) > threshold))
            for by_set in comparison.similarities
        ]

        value, *shares = comparison.rows[name]
        assert float(value) == threshold
        assert all(re.fullmatch(r"\d+\.\d%", share) for share in shares), shares
        assert [float(share.rstrip("%")) for share in shares] == pytest.approx(expected, abs=0.051), name
