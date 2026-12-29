"""Train the phrase chunker on the data that ``phrase-chunk-build-data`` writes.

Run ``python -m lang3s.training phrase-chunk-train --data-dir DIR --output-dir DIR``. The output directory has the files
of an installed ``phrase_chunk`` adapter and a README with the origins. It appears only when the training is complete.
"""

import json
import logging
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

import click
import torch

from lang3s.nlp.pipeline.heavy_tagger.task import Task
from lang3s.nlp.training.iob import IObTrainer, TokenDataset
from lang3s.training.embedding.build_data import pick_device
from lang3s.training.embedding.train import BASE_LICENSE, BASE_NAME, BASE_REVISION, refuse_existing
from lang3s.training.event.dataset import LabeledSentence, read_conll

logger = logging.getLogger(__name__)

NAME = "phrase_chunk"
# The settings of the adapter in use. The best epoch on the validation data is kept.
SETTINGS: dict[str, Any] = {
    "use_adapter": True,
    "dora_rank": 16,
    "lora_rank": 4,
    "use_attention": True,
    "num_attention_heads": 2,
    "dropout": 0.05,
    "window_radius": 2,
    "use_class_weights": False,
    "scheduler_name": "cosine",
    "warmup_ratio": 0.15,
    "patience": 5,
}


# --- data --------------------------------------------------------------------------------------------------------


class Extra(NamedTuple):
    """A file with more training sentences."""

    path: Path
    source: str
    license: str


class Data(NamedTuple):
    train: list[LabeledSentence]
    validation: list[LabeledSentence]
    extra: list[list[LabeledSentence]]
    """The sentences of every extra file, without those of the validation and test data."""
    manifest: dict[str, Any]


def load_data(data_dir: Path, extras: Sequence[Extra]) -> Data:
    train, validation, test, manifest = (
        data_dir / name for name in ("train.conll", "validation.conll", "test.conll", "manifest.json")
    )
    for path in (train, validation, test, manifest, *(extra.path for extra in extras)):
        if not path.is_file():
            raise click.ClickException(f"Missing data file: {path}")
    held_out = read_conll(validation)
    # The test data is read only to keep its sentences out of the training.
    held_out_words = {tuple(words) for words, _ in held_out + read_conll(test)}
    extra_sentences: list[list[LabeledSentence]] = []
    for extra in extras:
        sentences = read_conll(extra.path)
        kept = [sentence for sentence in sentences if tuple(sentence[0]) not in held_out_words]
        dropped = len(sentences) - len(kept)
        click.echo(f"{extra.path}: {len(kept)} sentences, dropped {dropped} that are in the validation or test data")
        extra_sentences.append(kept)
    return Data(read_conll(train), held_out, extra_sentences, json.loads(manifest.read_text(encoding="utf-8")))


def build_datasets(data: Data) -> tuple[TokenDataset, TokenDataset]:
    """The training and the validation dataset. Only the labels of the GUM training data are allowed."""
    label2idx = TokenDataset(data.train).label2idx
    sentences = [sentence for group in (data.train, *data.extra) for sentence in group]
    unknown = {label for _, labels in sentences + data.validation for label in labels} - label2idx.keys()
    if unknown:
        raise click.ClickException(f"The GUM training data lacks these labels: {', '.join(sorted(unknown))}")
    return TokenDataset(sentences, label2idx), TokenDataset(data.validation, label2idx)


# --- README ------------------------------------------------------------------------------------------------------


def _origin_row(role: str, name: str, license_name: str, sentences: int | str = "") -> str:
    if not license_name:
        raise click.ClickException(f"There is no license for {name}")
    return f"| {role} | {name} | {license_name} | {sentences} |"


def describe_origins(data: Data, extras: Sequence[Extra]) -> str:
    """The README table of the base model and every source of training and validation data, with their licenses."""
    manifest = data.manifest
    corpus = f"{manifest['corpus']} {manifest['release']}, {manifest['corpus_url']}"
    rows = [
        "| Role | Source | License | Sentences |",
        "| --- | --- | --- | --- |",
        _origin_row("Base model", f"{BASE_NAME}, revision {BASE_REVISION}", BASE_LICENSE),
        _origin_row("Annotations", corpus, manifest["annotation_license"]),
    ]
    for split, role in (("train", "Training text"), ("validation", "Validation text")):
        rows += [
            _origin_row(role, f"{document['name']}, {document['source']}", document["license"], document["sentences"])
            for document in manifest["documents"]
            if document["split"] == split
        ]
    rows += [
        _origin_row("More training data", extra.source, extra.license, len(sentences))
        for extra, sentences in zip(extras, data.extra, strict=True)
    ]
    return "\n".join(rows)


def build_readme(origins: str, manifest: Mapping[str, Any], settings: Mapping[str, Any], span_f1: float) -> str:
    return f"""# Lang3s phrase chunker

Finds the phrases of English sentences, with the labels of CoNLL-2000. It is an adapter for the Lang3s embedding model
and reads the output of that model's lower encoder layers, which are unchanged from the base model below.

## Origins and licenses

{origins}

Changes to {manifest["corpus"]}: {manifest["changes"]}

Citation: {manifest["citation"]}

Anyone who publishes this adapter must attribute the sources above under the licenses listed.

## Training

{"\n".join(f"- {name}: {value}" for name, value in settings.items())}
- Validation F1: {span_f1:.4f} (whole phrases; the epoch with the best validation score was kept)
"""


# --- training ----------------------------------------------------------------------------------------------------


class AdapterTrainer(IObTrainer):
    """Saves the adapter to ``directory`` instead of the installed adapters."""

    def __init__(self, directory: Path, **kwargs: Any) -> None:
        self.directory = directory
        super().__init__(**kwargs)

    def save_model(self, task: Task) -> None:
        self.directory.mkdir()
        torch.save(self.best_model, self.directory / f"{self.name}_head.pt")
        config_file = self.directory / f"{self.name}.config.json"
        config_file.write_text(task.model_dump_json(indent=2) + "\n", encoding="utf-8")


@click.command("phrase-chunk-train")
@click.option(
    "--data-dir",
    type=click.Path(path_type=Path),
    required=True,
    help="Directory written by phrase-chunk-build-data.",
)
@click.option(
    "--output-dir",
    type=click.Path(path_type=Path),
    required=True,
    help="Adapter directory to create. It must not exist yet.",
)
@click.option(
    "--extra-train",
    type=(click.Path(path_type=Path), str, str),
    multiple=True,
    metavar="FILE SOURCE LICENSE",
    help="CoNLL file to add to the training data, with its source and license for the README. Repeatable.",
)
@click.option("--epochs", type=click.IntRange(min=1), default=40, show_default=True, help="Most passes over the data.")
@click.option("--batch-size", type=click.IntRange(min=1), default=16, show_default=True, help="Sentences per step.")
@click.option(
    "--learning-rate",
    type=click.FloatRange(min=0, min_open=True),
    default=2e-4,
    show_default=True,
    help="Highest learning rate.",
)
@click.option("--seed", type=int, default=0, show_default=True, help="Decides the new weights and the order of data.")
def phrase_chunk_train_cli(
    data_dir: Path,
    output_dir: Path,
    extra_train: tuple[tuple[Path, str, str], ...],
    epochs: int,
    batch_size: int,
    learning_rate: float,
    seed: int,
) -> None:
    """Train the phrase chunker on GUM and any extra files."""
    refuse_existing(output_dir)
    try:
        extras = [Extra(*values) for values in extra_train]
        data = load_data(data_dir, extras)
        train, validation = build_datasets(data)
        # Described before training, so that a bad manifest does not waste the work.
        origins = describe_origins(data, extras)
        output_dir.parent.mkdir(parents=True, exist_ok=True)
        # The finished directory is moved out of the temporary one, which is removed however the training ends.
        with tempfile.TemporaryDirectory(dir=output_dir.parent, prefix=f".{output_dir.name}.") as temporary:
            directory = Path(temporary) / "adapter"
            torch.manual_seed(seed)
            trainer = AdapterTrainer(
                directory,
                name=NAME,
                annotation_type=NAME,
                lang="en",
                train_dataset=train,
                val_dataset=validation,
                # Without these two the trainer holds out training data and writes a report to the current directory.
                test_split=0.0,
                save_results=False,
                num_epochs=epochs,
                batch_size=batch_size,
                learning_rate=learning_rate,
                device=pick_device(),
                **SETTINGS,
            )
            trainer.train()
            settings = {
                "Training sentences": len(train),
                "Validation sentences": len(validation),
                "Most epochs": epochs,
                "Batch size": batch_size,
                "Learning rate": learning_rate,
                "Seed": seed,
                **SETTINGS,
            }
            readme = build_readme(origins, data.manifest, settings, trainer.eval_one_epoch()["span_f1"])
            (directory / "README.md").write_text(readme, encoding="utf-8")
            # A rename would replace an empty directory that was created in the meantime.
            refuse_existing(output_dir)
            directory.rename(output_dir)
    except click.ClickException:
        raise
    except Exception as error:
        logger.exception("Training the phrase chunker failed")
        raise click.ClickException(f"Could not train the phrase chunker: {type(error).__name__}") from error
    click.echo(f"Wrote the adapter to {output_dir}")
