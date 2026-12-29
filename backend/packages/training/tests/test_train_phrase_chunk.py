"""Story 200: ``phrase-chunk-train`` trains the phrase chunker on the data that ``phrase-chunk-build-data`` writes.

Everything runs offline on the CPU through the ``lang3s.training`` CLI, with the real ``IObTrainer`` on the tiny
embedding model of ``use_tiny_models``. The first letter of a word decides its phrase label, so little data is enough.
"""

import json
import re
import shutil
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import pytest
import torch
from click.testing import CliRunner, Result

from lang3s.core import config
from lang3s.nlp.embedding import Embedder
from lang3s.nlp.pipeline.core import annotate_parsed
from lang3s.nlp.pipeline.heavy_tagger import heavy_tagger_step
from lang3s.nlp.schema import AnnotationTypes, Document
from lang3s.nlp.training.iob import IObTrainer
from lang3s.training.__main__ import cli
from lang3s.training.event.dataset import write_conll

type Sentence = tuple[list[str], list[str]]
type UseTinyModels = Callable[[pytest.MonkeyPatch, Path], None]
type Parse = Callable[[str, list[Any]], None]

LABELS = {"a": "B-NP", "n": "I-NP", "v": "B-VP", "p": "B-PP", ".": "O"}
PATTERNS = ("a n v .", "a n v a n .", "a n v p a n .", "p a n a n v .", "a n p a n v a n .")
HEAD, CONFIG = "phrase_chunk_head.pt", "phrase_chunk.config.json"

# Unlike the values of the real corpus, so they can only come from the manifest.
RELEASE = "V99.7"
ANNOTATION_LICENSE = "Annotation License 1.5"
DOCUMENTS = [
    ("GUM_news_one", "train", "https://example.org/news/one", "News License 2.5"),
    ("GUM_bio_two", "train", "https://example.org/bio/two", "Bio License 3.0"),
    ("GUM_voyage_three", "validation", "https://example.org/voyage/three", "Voyage License 3.5"),
    ("GUM_news_four", "test", "https://example.org/news/four", "News License 2.5"),
]


def make_sentences(seed: int, count: int) -> list[Sentence]:
    rng = np.random.default_rng(seed)

    def word(letter: str) -> str:
        return letter if letter == "." else letter + "".join(rng.choice(list("bcdefghijklm"), 3))

    patterns = [PATTERNS[index % len(PATTERNS)].split() for index in range(count)]
    return [([word(letter) for letter in letters], [LABELS[letter] for letter in letters]) for letters in patterns]


TRAIN, VALIDATION, TEST = make_sentences(1, 60), make_sentences(2, 10), make_sentences(3, 10)


def write_data(directory: Path) -> Path:
    for split, sentences in (("train", TRAIN), ("validation", VALIDATION), ("test", TEST)):
        write_conll(sentences, directory / f"{split}.conll")
    manifest = {
        "corpus": "GUM",
        "corpus_url": "https://example.org/gum/",
        "release": RELEASE,
        "annotation_license": ANNOTATION_LICENSE,
        "citation": "Example, A. (2017) The corpus.",
        "changes": "Phrase labels were derived.",
        "documents": [
            {"name": name, "split": split, "source": source, "license": license_name, "sentences": 10}
            for name, split, source, license_name in DOCUMENTS
        ],
    }
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def train(data_dir: Path, output_dir: Path, *options: str, epochs: int = 1, seed: int = 0) -> Result:
    args = ["phrase-chunk-train", "--data-dir", str(data_dir), "--output-dir", str(output_dir)]
    settings = ["--epochs", str(epochs), "--batch-size", "8", "--learning-rate", "1e-3", "--seed", str(seed)]
    return CliRunner().invoke(cli, [*args, *settings, *options])


def assert_exits_with_error(result: Result) -> None:
    assert result.exit_code == 1, result.output
    # CliRunner also reports exit code 1 for an uncaught exception, which would be a traceback for the user.
    assert isinstance(result.exception, SystemExit), repr(result.exception)


class Workspace(NamedTuple):
    data_dir: Path
    output_dir: Path
    trainers: list[IObTrainer]
    """Every trainer that was created."""

    def files(self) -> set[Path]:
        """Everything outside the data directory and the storage root, whose adapters directory must stay absent."""
        assert not config.adapters_dir.exists()
        root = self.data_dir.parent
        return {path for path in root.rglob("*") if not path.is_relative_to(self.data_dir)}


@pytest.fixture(scope="module")
def root_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The storage root. The tiny embedding model is written to it once."""
    return tmp_path_factory.mktemp("root")


@pytest.fixture
def workspace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, root_dir: Path, use_tiny_models: UseTinyModels
) -> Workspace:
    """The current directory holds only the training data, so that any other file is one the command wrote."""
    use_tiny_models(monkeypatch, root_dir)
    monkeypatch.chdir(tmp_path)
    trainers: list[IObTrainer] = []
    create = IObTrainer.__init__

    def record(self: IObTrainer, **kwargs: Any) -> None:
        trainers.append(self)
        create(self, **kwargs)

    monkeypatch.setattr(IObTrainer, "__init__", record)
    return Workspace(write_data(tmp_path / "data"), tmp_path / "new-chunker", trainers)


def test_output_directory_works_as_the_phrase_chunk_adapter(
    workspace: Workspace,
    tmp_path_factory: pytest.TempPathFactory,
    use_tiny_models: UseTinyModels,
    whitespace_nlp: Parse,
) -> None:
    result = train(workspace.data_dir, workspace.output_dir, epochs=8)

    assert result.exit_code == 0, result.output
    output = {workspace.output_dir / name for name in (HEAD, CONFIG, "README.md")}
    # Nothing else is left behind, for example the report that the trainer can write to the current directory.
    assert workspace.files() == {workspace.output_dir, *output}

    installed = tmp_path_factory.mktemp("installed")
    shutil.copytree(workspace.output_dir, installed / "models" / "adapters" / "phrase_chunk")
    document = Document.create_text_document(
        document_id="new",
        document_title="new",
        document_metadata={"language": "en"},
        text_content="abcd nefg vhij pcdm abkl nmde . pcab adef nghi abba ncde vkkl .",
    )
    whitespace_nlp("en", [document])
    with pytest.MonkeyPatch.context() as monkeypatch:
        use_tiny_models(monkeypatch, installed)
        annotate_parsed([document], [heavy_tagger_step])

    chunks = document.text.annotations_of_type(AnnotationTypes.PHRASE_CHUNK)
    assert sorted((chunk.start, chunk.end, chunk.value) for chunk in chunks) == [
        (0, 2, "NP"),
        (2, 3, "VP"),
        (3, 4, "PP"),
        (4, 6, "NP"),
        (7, 8, "PP"),
        (8, 10, "NP"),
        (10, 12, "NP"),
        (12, 13, "VP"),
    ]


def sentences_of(dataset: Any) -> list[Sentence]:
    samples = [dataset[index] for index in range(len(dataset))]
    return sorted((list(sample["text"]), list(sample["label"])) for sample in samples)


def test_extra_files_are_used_only_for_training(workspace: Workspace, tmp_path: Path) -> None:
    first, second = make_sentences(4, 5), make_sentences(5, 2)
    # The words decide, not the labels.
    relabeled = (VALIDATION[1][0], ["O"] * len(VALIDATION[1][0]))
    # The start of a validation sentence is another sentence.
    start = (VALIDATION[2][0][:3], VALIDATION[2][1][:3])
    files = tmp_path / "data" / "extra-one.conll", tmp_path / "data" / "extra-two.conll"
    write_conll([*first, VALIDATION[0], relabeled, TEST[0], start], files[0])
    write_conll(second, files[1])
    sources = [("https://example.org/extra-one", "Extra License 6.0"), ("Example Extra Corpus", "Extra License 7.0")]
    options = [
        value
        for file, (source, license_name) in zip(files, sources, strict=True)
        for value in ("--extra-train", str(file), source, license_name)
    ]

    result = train(workspace.data_dir, workspace.output_dir, *options)

    assert result.exit_code == 0, result.output
    (trainer,) = workspace.trainers
    # The whole training split is used: the trainer must not hold out a part of it.
    assert sentences_of(trainer.train_dataset) == sorted([*TRAIN, *first, start, *second])
    assert sentences_of(trainer.val_dataset) == sorted(VALIDATION)
    dropped = [line for line in result.output.splitlines() if re.search(r"(?i)\bdropp", line)]
    assert any(re.search(r"\b3\b", line) for line in dropped), result.output

    readme = (workspace.output_dir / "README.md").read_text(encoding="utf-8")
    origins = [("FacebookAI/xlm-roberta-base", "MIT"), (RELEASE, ANNOTATION_LICENSE), *sources]
    origins += [(source, license_name) for _, split, source, license_name in DOCUMENTS if split != "test"]
    for name, license_name in origins:
        assert any(name in line and license_name in line for line in readme.splitlines()), (name, license_name)


def test_saves_the_epoch_that_is_best_on_the_validation_data(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    scores = [0.2, 0.8, 0.4]
    weights: list[dict[str, torch.Tensor]] = []
    evaluate = IObTrainer.eval_one_epoch

    def scripted(self: IObTrainer, *args: Any, **kwargs: Any) -> dict[str, Any]:
        metrics = evaluate(self, *args, **kwargs)
        # The trainer may evaluate once more after the last epoch.
        score = scores[len(weights)] if len(weights) < len(scores) else 0.0
        weights.append({name: weight.detach().cpu().clone() for name, weight in self.clf.state_dict().items()})
        return metrics | {"span_f1": score, "token_f1": score}

    monkeypatch.setattr(IObTrainer, "eval_one_epoch", scripted)

    result = train(workspace.data_dir, workspace.output_dir, epochs=len(scores))

    assert result.exit_code == 0, result.output
    saved = torch.load(workspace.output_dir / HEAD, weights_only=True)
    same = [all(torch.equal(saved[name], epoch[name]) for name in saved) for epoch in weights[: len(scores)]]
    assert same == [False, True, False]


def test_the_seed_decides_the_weights(workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    heads: list[dict[str, torch.Tensor]] = []
    for name, seed in (("first", 7), ("again", 7), ("other", 8)):
        # As in a new process: building the embedder uses random numbers too.
        monkeypatch.setattr(Embedder, "_instance", None)
        result = train(workspace.data_dir, tmp_path / name, seed=seed)
        assert result.exit_code == 0, result.output
        heads.append(torch.load(tmp_path / name / HEAD, weights_only=True))

    first, again, other = heads
    assert all(torch.equal(first[name], again[name]) for name in first)
    assert not all(torch.equal(first[name], other[name]) for name in first)


def test_existing_output_directory_is_left_alone(workspace: Workspace) -> None:
    workspace.output_dir.mkdir()
    head = workspace.output_dir / HEAD
    head.write_bytes(b"current adapter")

    result = train(workspace.data_dir, workspace.output_dir)

    assert_exits_with_error(result)
    assert str(workspace.output_dir) in result.output
    assert workspace.trainers == []
    assert workspace.files() == {workspace.output_dir, head}
    assert head.read_bytes() == b"current adapter"


@pytest.mark.parametrize("name", ["train.conll", "validation.conll", "test.conll", "manifest.json"])
def test_missing_data_file_stops_the_training(workspace: Workspace, name: str) -> None:
    (workspace.data_dir / name).unlink()

    result = train(workspace.data_dir, workspace.output_dir)

    assert_exits_with_error(result)
    assert name in result.output
    assert workspace.files() == set()


@pytest.mark.parametrize("place", ["validation", "extra"])
def test_label_that_the_training_data_lacks_stops_the_training(workspace: Workspace, place: str) -> None:
    unknown: Sequence[Sentence] = [(["qabc", "."], ["B-ADJP", "O"])]
    options: list[str] = []
    if place == "validation":
        write_conll([*VALIDATION, *unknown], workspace.data_dir / "validation.conll")
    else:
        file = workspace.data_dir / "extra.conll"
        write_conll([*make_sentences(4, 5), *unknown], file)
        options = ["--extra-train", str(file), "Example Extra Corpus", "Extra License 7.0"]

    result = train(workspace.data_dir, workspace.output_dir, *options)

    assert_exits_with_error(result)
    assert "ADJP" in result.output
    assert workspace.trainers == []
    assert workspace.files() == set()


@pytest.mark.parametrize(("owner", "function"), [(IObTrainer, "train_one_epoch"), (torch, "save")])
def test_failed_training_leaves_no_files(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, owner: Any, function: str
) -> None:
    def fail(*_: Any, **__: Any) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr(owner, function, fail)

    result = train(workspace.data_dir, workspace.output_dir)

    assert_exits_with_error(result)
    assert len(workspace.trainers) == 1, result.output
    assert workspace.files() == set()
