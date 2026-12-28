"""Story 198: ``embedding-train`` trains the embedding model on the data that ``embedding-build-data`` writes.

Everything runs offline on the CPU through the ``lang3s.training`` CLI. ``load_base`` (the only function that downloads)
returns the tiny model of ``make_encoder``, whose top two layers are the ones to train.
"""

import importlib
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import pytest
import torch
from click.testing import CliRunner, Result
from transformers import AutoModel, AutoTokenizer

from lang3s.core import config
from lang3s.nlp.embedding import Embedder
from lang3s.training.__main__ import cli

type MakeEncoder = Callable[[int], tuple[Any, Any]]

EPOCHS = 4
TRAINED_LAYERS = ("encoder.layer.2.", "encoder.layer.3.")
TEACHER = {"name": "example/teacher", "revision": "a" * 40, "license": "Teacher License 1.0"}
SOURCES = [
    {"language": "en", "name": "news", "dataset": "example/news-en", "license": "News License 2.5"},
    {"language": "es", "name": "sentences", "dataset": "example/sentences-es", "license": "Sentence License 2.0"},
    {"language": "ja", "name": "articles", "dataset": "example/articles-ja", "license": "Article License 3.0 and GFDL"},
]


def write_data(directory: Path) -> Path:
    """Texts use the first or the second half of the alphabet, and the teacher gives the halves opposite vectors.

    Predicting one vector for every text, or pairing texts with the wrong vectors, therefore does not lower the loss.
    """
    rng = np.random.default_rng(198)
    direction = rng.standard_normal(768)
    directory.mkdir()
    for split, count in (("train", 96), ("heldout", 32)):
        records: list[dict[str, str]] = []
        vectors: list[np.ndarray] = []
        for index in range(count):
            half = index % 2
            words = ["".join(rng.choice(list("nopqrstuvwxyz" if half else "abcdefghijklm"), 4)) for _ in range(8)]
            source = SOURCES[index % len(SOURCES)]
            text = " ".join(words[: rng.integers(2, 9)])
            records.append({"text": text, "language": source["language"], "source": source["name"]})
            vectors.append((1 if half else -1) * direction + 0.1 * rng.standard_normal(768))
        lines = "".join(json.dumps(record) + "\n" for record in records)
        (directory / f"{split}.jsonl").write_text(lines, encoding="utf-8")
        np.save(directory / f"{split}.npy", np.stack(vectors).astype(np.float16))
    manifest = json.dumps({"seed": 0, "teacher": TEACHER, "sources": SOURCES})
    (directory / "manifest.json").write_text(manifest, encoding="utf-8")
    return directory


class FakeBase:
    """Stands in for the pinned base model and counts how often it is loaded."""

    def __init__(self, make_encoder: MakeEncoder) -> None:
        self.tokenizer, self.model = make_encoder(0)
        self.weights = {name: weight.clone() for name, weight in self.model.state_dict().items()}
        self.loads = 0

    def load(self) -> tuple[Any, Any]:
        self.loads += 1
        return self.tokenizer, self.model


def patch_base(monkeypatch: pytest.MonkeyPatch, make_encoder: MakeEncoder) -> FakeBase:
    module = importlib.import_module("lang3s.training.embedding.train")
    base = FakeBase(make_encoder)
    monkeypatch.setattr(module, "load_base", base.load)
    monkeypatch.setattr(module, "pick_device", lambda: "cpu")
    return base


@pytest.fixture
def base(monkeypatch: pytest.MonkeyPatch, make_encoder: MakeEncoder) -> FakeBase:
    return patch_base(monkeypatch, make_encoder)


def train(data_dir: Path, output_dir: Path) -> Result:
    args = ["embedding-train", "--data-dir", str(data_dir), "--output-dir", str(output_dir)]
    options = ["--epochs", str(EPOCHS), "--batch-size", "16", "--learning-rate", "3e-4"]
    return CliRunner().invoke(cli, [*args, *options])


def assert_exits_with_error(result: Result) -> None:
    assert result.exit_code == 1, result.output
    # CliRunner also reports exit code 1 for an uncaught exception, which would be a traceback for the user.
    assert isinstance(result.exception, SystemExit), repr(result.exception)


class Trained(NamedTuple):
    root_dir: Path
    data_dir: Path
    model_dir: Path
    expansion: Path
    base_weights: dict[str, torch.Tensor]
    output: str


@pytest.fixture(scope="module")
def trained(tmp_path_factory: pytest.TempPathFactory, make_encoder: MakeEncoder) -> Trained:
    """One finished training run, written where ``Embedder`` looks for its model."""
    root_dir = tmp_path_factory.mktemp("trained")
    data_dir = write_data(root_dir / "data")
    model_dir = root_dir / "models" / "embedding"
    with pytest.MonkeyPatch.context() as monkeypatch:
        base = patch_base(monkeypatch, make_encoder)
        result = train(data_dir, model_dir)
    assert result.exit_code == 0, result.output
    return Trained(
        root_dir, data_dir, model_dir, model_dir.with_name("embedding-expansion.pt"), base.weights, result.output
    )


def test_embedder_loads_the_output_directory(trained: Trained, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "root_dir", trained.root_dir)
    monkeypatch.setattr(config, "embedder_inference_device", "cpu")
    monkeypatch.setattr(Embedder, "_instance", None)

    vectors = np.stack(Embedder()(["the cat sat", "a dog"]).sentence_embeddings)

    assert vectors.shape == (2, 384)
    np.testing.assert_allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-5)
    # The expansion is beside the model directory, and no temporary files are left.
    assert set(trained.model_dir.parent.iterdir()) == {trained.model_dir, trained.expansion}


def test_only_the_top_two_layers_change(trained: Trained) -> None:
    weights = AutoModel.from_pretrained(trained.model_dir).state_dict()

    changed = {name for name, weight in trained.base_weights.items() if not torch.equal(weights[name], weight)}
    assert {name for name in changed if not name.startswith(TRAINED_LAYERS)} == set()
    for layer in TRAINED_LAYERS:
        assert any(name.startswith(layer) for name in changed), f"{layer} was not trained"


@torch.no_grad()
def held_out_loss(run: Trained) -> float:
    """The mean squared error between the raw teacher vectors and the unit-length rebuilt vectors."""
    tokenizer = AutoTokenizer.from_pretrained(run.model_dir)
    encoder = AutoModel.from_pretrained(run.model_dir).eval()
    compression, expansion = torch.nn.Linear(768, 384), torch.nn.Linear(384, 768)
    compression.load_state_dict(torch.load(run.model_dir / "nli_compressed.pt", weights_only=True))
    expansion.load_state_dict(torch.load(run.expansion, weights_only=True))

    lines = (run.data_dir / "heldout.jsonl").read_text(encoding="utf-8").splitlines()
    rebuilt: list[torch.Tensor] = []
    for line in lines:
        # One text at a time, so there is no padding.
        tokens = encoder(**tokenizer(json.loads(line)["text"], return_tensors="pt")).last_hidden_state[0]
        vector = expansion(compression(tokens.mean(dim=0)))
        rebuilt.append(vector / vector.norm())
    teacher = torch.from_numpy(np.load(run.data_dir / "heldout.npy").astype(np.float32))
    return torch.mean((torch.stack(rebuilt) - teacher) ** 2).item()


def test_held_out_loss_falls_and_belongs_to_the_saved_model(trained: Trained) -> None:
    losses = [float(loss) for loss in re.findall(r"(?i)held.?out loss\D*(\d[\d.]*(?:e[+-]?\d+)?)", trained.output)]

    assert len(losses) == EPOCHS, trained.output
    # A model that learned nothing about the texts stays at about 1.0; the best possible loss is about 0.93.
    assert losses[-1] < losses[0] - 0.005
    assert losses[-1] == pytest.approx(held_out_loss(trained), abs=1e-3)


def test_readme_lists_the_origins_with_their_licenses(trained: Trained) -> None:
    lines = (trained.model_dir / "README.md").read_text(encoding="utf-8").splitlines()

    origins = [("xlm-roberta-base", "MIT"), (TEACHER["name"], TEACHER["license"])]
    origins += [(source["dataset"], source["license"]) for source in SOURCES]
    for name, license_name in origins:
        assert any(name in line and license_name in line for line in lines), (name, license_name)


@pytest.mark.parametrize("existing", ["embedding/nli_compressed.pt", "embedding-expansion.pt"])
def test_existing_output_is_left_alone(base: FakeBase, tmp_path: Path, existing: str) -> None:
    data_dir = write_data(tmp_path / "data")
    models_dir = tmp_path / "models"
    file = models_dir / existing
    file.parent.mkdir(parents=True)
    file.write_bytes(b"current model")
    before = set(models_dir.rglob("*"))

    result = train(data_dir, models_dir / "embedding")

    assert_exits_with_error(result)
    # The model directory, or the expansion file beside it.
    assert str(models_dir / Path(existing).parts[0]) in result.output
    assert set(models_dir.rglob("*")) == before
    assert file.read_bytes() == b"current model"
    assert base.loads == 0


@pytest.mark.parametrize("origin", ["example/sentences-es", "example/teacher"])
def test_origin_without_a_license_stops_the_training(base: FakeBase, tmp_path: Path, origin: str) -> None:
    data_dir = write_data(tmp_path / "data")
    manifest = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
    for entry in (manifest["teacher"], *manifest["sources"]):
        if origin in (entry["name"], entry.get("dataset")):
            del entry["license"]
    (data_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    result = train(data_dir, tmp_path / "embedding")

    assert_exits_with_error(result)
    assert origin in result.output
    assert base.loads == 0
    assert list(tmp_path.iterdir()) == [data_dir]


def not_a_number(split: str) -> Callable[[Path, FakeBase], None]:
    def break_run(data_dir: Path, base: FakeBase) -> None:
        vectors = np.load(data_dir / f"{split}.npy")
        vectors[-1, 5] = np.nan
        np.save(data_dir / f"{split}.npy", vectors)

    return break_run


def disk_full(data_dir: Path, base: FakeBase) -> None:
    def save_pretrained(*_: Any, **__: Any) -> None:
        raise OSError("No space left on device")

    base.tokenizer.save_pretrained = save_pretrained


@pytest.mark.parametrize(
    "break_run",
    [
        pytest.param(not_a_number("train"), id="train-loss-not-finite"),
        pytest.param(not_a_number("heldout"), id="held-out-loss-not-finite"),
        pytest.param(disk_full, id="disk-full"),
    ],
)
def test_failed_training_leaves_no_files(
    base: FakeBase, tmp_path: Path, break_run: Callable[[Path, FakeBase], None]
) -> None:
    data_dir = write_data(tmp_path / "data")
    break_run(data_dir, base)

    result = train(data_dir, tmp_path / "embedding")

    assert_exits_with_error(result)
    assert base.loads == 1
    assert list(tmp_path.iterdir()) == [data_dir]
