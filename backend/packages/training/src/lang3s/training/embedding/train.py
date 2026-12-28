"""Train the embedding model on the data that ``embedding-build-data`` writes.

Run ``python -m lang3s.training embedding-train --data-dir DIR --output-dir DIR``. The top two layers of the base model
and a compression to 384 values learn to rebuild the teacher's vectors through an expansion layer, which only training
uses. The model directory and ``<output-dir>-expansion.pt`` beside it appear only when the training is complete.
"""

import json
import logging
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple

import click
import numpy as np
import torch
from torch.nn.functional import mse_loss, normalize
from transformers import AutoModel, AutoTokenizer

from lang3s.training.embedding.build_data import mean_pool, pick_device

logger = logging.getLogger(__name__)

BASE_NAME = "FacebookAI/xlm-roberta-base"
BASE_REVISION = "e73636d4f797dec63c3081bb6ed5c7b0bb3f2089"
BASE_LICENSE = "MIT"

TRAINED_LAYERS = 2
TEACHER_SIZE = 768
COMPRESSED_SIZE = 384
MAX_TOKENS = 128
LOG_STEPS = 200


# --- data --------------------------------------------------------------------------------------------------------


class Split(NamedTuple):
    texts: list[str]
    vectors: np.ndarray
    """Memory-mapped float16 teacher vectors, one row per text."""


def load_split(data_dir: Path, name: str) -> Split:
    with (data_dir / f"{name}.jsonl").open(encoding="utf-8") as file:
        texts = [json.loads(line)["text"] for line in file]
    vectors = np.load(data_dir / f"{name}.npy", mmap_mode="r")
    if len(texts) != len(vectors):
        raise click.ClickException(f"{data_dir}: {name} has {len(texts)} texts but {len(vectors)} vectors")
    return Split(texts, vectors)


def load_data(data_dir: Path) -> tuple[Split, Split, dict[str, Any]]:
    """The training split, the held-out split and the manifest."""
    for name in ("train.jsonl", "train.npy", "heldout.jsonl", "heldout.npy", "manifest.json"):
        if not (data_dir / name).is_file():
            raise click.ClickException(f"Missing data file: {data_dir / name}")
    manifest = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
    return load_split(data_dir, "train"), load_split(data_dir, "heldout"), manifest


# --- model -------------------------------------------------------------------------------------------------------


def load_base() -> tuple[Any, Any]:
    """The tokenizer and the encoder of the pinned base model."""
    tokenizer = AutoTokenizer.from_pretrained(BASE_NAME, revision=BASE_REVISION)
    return tokenizer, AutoModel.from_pretrained(BASE_NAME, revision=BASE_REVISION, dtype=torch.float32)


class Student(torch.nn.Module):
    """The encoder with its top layers trainable, the compression, and the expansion back to the teacher's size."""

    def __init__(self, tokenizer: Any, encoder: Any) -> None:
        super().__init__()
        self.tokenizer = tokenizer
        self.encoder = encoder.requires_grad_(False)
        for layer in encoder.encoder.layer[-TRAINED_LAYERS:]:
            layer.requires_grad_(True)
        self.compression = torch.nn.Linear(TEACHER_SIZE, COMPRESSED_SIZE)
        self.expansion = torch.nn.Linear(COMPRESSED_SIZE, TEACHER_SIZE)

    def loss(self, split: Split, rows: np.ndarray) -> torch.Tensor:
        """The error between the raw teacher vectors and the unit-length rebuilt vectors of some rows."""
        device = self.compression.weight.device
        batch = self.tokenizer(
            [split.texts[row] for row in rows],
            padding=True,
            truncation=True,
            max_length=MAX_TOKENS,
            return_tensors="pt",
        ).to(device)
        # The frozen layers need no gradients, so autograd starts recording at the first trained layer.
        pooled = mean_pool(self.encoder(**batch).last_hidden_state, batch["attention_mask"])
        rebuilt = normalize(self.expansion(self.compression(pooled)), dim=1)
        return mse_loss(rebuilt, torch.from_numpy(split.vectors[rows].astype(np.float32)).to(device))


# --- training ----------------------------------------------------------------------------------------------------


def finite_mean(total: torch.Tensor, count: int, name: str) -> float:
    """Read a summed loss from the device, which waits for all queued work, and stop if it is not finite."""
    mean = total.item() / count
    if not np.isfinite(mean):
        raise click.ClickException(f"The {name} loss is not finite")
    return mean


def train_epoch(
    student: Student, optimizer: torch.optim.Optimizer, split: Split, order: np.ndarray, batch_size: int
) -> None:
    total = torch.zeros((), device=student.compression.weight.device)
    first, started = 0, time.perf_counter()
    steps = -(-len(order) // batch_size)
    for step in range(1, steps + 1):
        loss = student.loss(split, order[(step - 1) * batch_size : step * batch_size])
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
        total += loss.detach()
        if step % LOG_STEPS == 0 or step == steps:
            mean = finite_mean(total, step - first, "training")
            texts = min(step * batch_size, len(order)) - first * batch_size
            speed = texts / (time.perf_counter() - started)
            click.echo(f"step {step} of {steps}, loss {mean:.6f}, {speed:.0f} texts/s", err=True)
            total.zero_()
            first, started = step, time.perf_counter()


@torch.inference_mode()
def held_out_loss(student: Student, split: Split, batch_size: int) -> float:
    total = torch.zeros((), device=student.compression.weight.device)
    for start in range(0, len(split.texts), batch_size):
        rows = np.arange(start, min(start + batch_size, len(split.texts)))
        total += student.loss(split, rows) * len(rows)
    return finite_mean(total, len(split.texts), "held-out")


def train_model(
    student: Student, train: Split, held_out: Split, epochs: int, batch_size: int, learning_rate: float, seed: int
) -> float:
    """Train the student and return its last held-out loss."""
    # Eval mode turns dropout off. PyTorch's scaled dot product attention does not support dropout on MPS, and in a
    # trial on 60,000 texts training without dropout scored at least as well.
    student.eval()
    trainable = [parameter for parameter in student.parameters() if parameter.requires_grad]
    optimizer = torch.optim.AdamW(trainable, lr=learning_rate)
    rng = np.random.default_rng(seed)
    loss = float("nan")
    for epoch in range(1, epochs + 1):
        click.echo(f"Epoch {epoch} of {epochs}", err=True)
        train_epoch(student, optimizer, train, rng.permutation(len(train.texts)), batch_size)
        loss = held_out_loss(student, held_out, batch_size)
        click.echo(f"held-out loss {loss:.6f}")
    return loss


# --- output files ------------------------------------------------------------------------------------------------


def _table_row(role: str, origin: Mapping[str, Any]) -> str:
    name = origin.get("dataset") or origin["name"]
    if not origin.get("license"):
        raise click.ClickException(f"The data manifest has no license for {name}")
    cells = [origin.get(field) for field in ("config", "revision", "license", "texts")]
    return "| " + " | ".join("" if cell is None else str(cell) for cell in (role, name, *cells)) + " |"


def describe_origins(manifest: Mapping[str, Any]) -> str:
    """The README table of the base model, the teacher and the training sources, with their licenses."""
    base = {"name": BASE_NAME, "revision": BASE_REVISION, "license": BASE_LICENSE}
    rows = [
        "| Role | Name | Config | Revision | License | Texts |",
        "| --- | --- | --- | --- | --- | --- |",
        _table_row("Base model", base),
        _table_row("Teacher", manifest["teacher"]),
        *(_table_row(f"Training texts ({source['language']})", source) for source in manifest["sources"]),
    ]
    return "\n".join(rows)


def build_readme(origins: str, settings: Mapping[str, Any], frozen_layers: int, loss: float) -> str:
    return f"""# Lang3s embedding model

An encoder for English, Spanish and Japanese text. The mean of the last hidden state over a text's tokens, compressed to
{COMPRESSED_SIZE} values by the linear layer in `nli_compressed.pt`, is the text's vector. The model was
trained to rebuild the teacher's vectors.

The embeddings and layers 1-{frozen_layers} are unchanged from the base model. Only the last {TRAINED_LAYERS} layers and
the compression were trained.

## Origins and licenses

{origins}

The training texts were written by the contributors of the sources above. Anyone who publishes this model must attribute
them, the base model and the teacher under the licenses listed.

## Training

{"\n".join(f"- {name}: {value}" for name, value in settings.items())}
- Longest text: {MAX_TOKENS} tokens
- Optimizer: AdamW with a constant learning rate, no dropout
- Held-out loss: {loss:.6f} (mean squared error between the teacher's vector and the unit-length rebuilt vector)
"""


def refuse_existing(*paths: Path) -> None:
    for path in paths:
        if path.exists():
            raise click.ClickException(f"Output already exists: {path}")


def save_layer(layer: torch.nn.Module, path: Path) -> None:
    torch.save({name: weight.cpu() for name, weight in layer.state_dict().items()}, path)


def publish(directory: Path, output_dir: Path, expansion: Path, expansion_path: Path) -> None:
    """Move the finished model directory and expansion file into place: both or neither."""
    # Training takes hours, and a rename would replace a file that was created in the meantime.
    refuse_existing(output_dir, expansion_path)
    expansion.rename(expansion_path)
    try:
        directory.rename(output_dir)
    except BaseException:
        expansion_path.unlink()
        raise


# --- command -----------------------------------------------------------------------------------------------------


@click.command("embedding-train")
@click.option(
    "--data-dir",
    type=click.Path(path_type=Path, exists=True, file_okay=False),
    required=True,
    help="Directory written by embedding-build-data.",
)
@click.option(
    "--output-dir",
    type=click.Path(path_type=Path),
    required=True,
    help="Model directory to create. It must not exist yet.",
)
@click.option("--epochs", type=click.IntRange(min=1), default=3, show_default=True, help="Passes over the texts.")
@click.option("--batch-size", type=click.IntRange(min=1), default=32, show_default=True, help="Texts per step.")
@click.option(
    "--learning-rate",
    type=click.FloatRange(min=0, min_open=True),
    default=2e-5,
    show_default=True,
    help="Constant learning rate.",
)
@click.option("--seed", type=int, default=0, show_default=True, help="Decides the new layers and the order of texts.")
def embedding_train_cli(
    data_dir: Path, output_dir: Path, epochs: int, batch_size: int, learning_rate: float, seed: int
) -> None:
    """Train the embedding model to rebuild the teacher's vectors."""
    expansion_path = output_dir.parent / f"{output_dir.name}-expansion.pt"
    refuse_existing(output_dir, expansion_path)
    try:
        train, held_out, manifest = load_data(data_dir)
        # Described before training, so that a bad manifest does not waste hours of work.
        origins = describe_origins(manifest)
        output_dir.parent.mkdir(parents=True, exist_ok=True)
        # The finished files are moved out of the temporary directory, which is removed however the training ends.
        with tempfile.TemporaryDirectory(dir=output_dir.parent, prefix=f".{output_dir.name}.") as temporary:
            directory, expansion = Path(temporary) / "model", Path(temporary) / "expansion.pt"
            torch.manual_seed(seed)
            tokenizer, encoder = load_base()
            # Saved before its first use, which would add the training truncation and padding to its files.
            tokenizer.save_pretrained(directory)
            student = Student(tokenizer, encoder).to(pick_device())
            loss = train_model(student, train, held_out, epochs, batch_size, learning_rate, seed)

            encoder.save_pretrained(directory)
            save_layer(student.compression, directory / "nli_compressed.pt")
            save_layer(student.expansion, expansion)
            settings = {
                "Training texts": len(train.texts),
                "Held-out texts": len(held_out.texts),
                "Epochs": epochs,
                "Batch size": batch_size,
                "Learning rate": learning_rate,
                "Seed": seed,
            }
            readme = build_readme(origins, settings, encoder.config.num_hidden_layers - TRAINED_LAYERS, loss)
            (directory / "README.md").write_text(readme, encoding="utf-8")
            publish(directory, output_dir, expansion, expansion_path)
    except click.ClickException:
        raise
    except Exception as error:
        logger.exception("Training the embedding model failed")
        raise click.ClickException(f"Could not train the model: {type(error).__name__}") from error
    click.echo(f"Wrote the model to {output_dir} and the expansion layer to {expansion_path}")
