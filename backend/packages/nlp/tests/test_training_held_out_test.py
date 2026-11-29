"""Story 043: final training scores come from a held-out test split.

Every example in the fake datasets carries a unique integer id. The patched ``_precompute_samples`` writes that id
into the first feature of each cached sample, and the fake head records the ids it sees in eval mode. That lets the
tests tell exactly which split each dataloader (and each evaluation pass) used, without models, GPUs, or network.
"""

import logging
from pathlib import Path
from typing import Any, cast

import pytest
import torch
from pydantic import ValidationError
from torch.utils.data import DataLoader

from lang3s.nlp.pipeline.heavy_tagger.typedefs import TaskType
from lang3s.nlp.training import train_classifier, train_iob
from lang3s.nlp.training.iob import IObTrainer, TokenDataset
from lang3s.nlp.training.sentenceclf import SentenceClassifierTrainer
from lang3s.nlp.training.trainer import Lang3sDataset, TrainerParams

HIDDEN = 4
TASK_NAME = "ner_run"  # deliberately free of the word "test" so label assertions are unambiguous


# --------------------------------------------------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------------------------------------------------


class _FakeEmbedder:
    """Stands in for the real Embedder; the patched ``_precompute_samples`` never calls it."""

    device: str = "cpu"

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the real embedder must not be used in these tests")


class _RecordingHead(torch.nn.Module):
    """Tiny head compatible with both trainers. Records the example ids it sees while in eval mode."""

    def __init__(self, num_labels: int):
        super().__init__()
        self.linear = torch.nn.Linear(HIDDEN, num_labels)
        self.eval_ids: list[int] = []

    def forward(self, hidden, labels=None, mask=None, return_logits: bool = False):
        ids = hidden[:, 0, 0] if hidden.ndim == 3 else hidden[:, 0]
        if not self.training:
            self.eval_ids.extend(int(round(float(i))) for i in ids)
        logits = self.linear(hidden)
        loss = (logits**2).mean()
        return logits, loss


def _token_id(tokens: list[str]) -> int:
    return int(tokens[0][1:])


def _fake_iob_precompute(self: IObTrainer, dataloader: DataLoader) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    for batch in dataloader:
        for tokens, gold in zip(batch["text"], batch["label"]):
            ex_id = _token_id(tokens)
            emb = torch.zeros((len(tokens), HIDDEN), dtype=torch.float32)
            emb[:, 0] = float(ex_id)
            samples.append(
                {
                    "embeddings": emb,
                    "labels": torch.tensor([self.label2idx[g] for g in gold], dtype=torch.long),
                    "word_ids": list(range(len(tokens))),
                    "text": tokens,
                    "label": gold,
                }
            )
    return samples


def _fake_clf_precompute(self: SentenceClassifierTrainer, dataloader: DataLoader) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    for batch in dataloader:
        for text, label in zip(batch["text"], batch["label"]):
            hidden = torch.zeros((HIDDEN,), dtype=torch.float32)
            hidden[0] = float(int(text[1:]))
            samples.append({"hidden": hidden, "labels": torch.as_tensor(label, dtype=torch.long).clone()})
    return samples


class _SentenceDataset(Lang3sDataset):
    def __init__(self, ids: list[int], labels: list[str], label2idx: dict[str, int] | None = None):
        super().__init__()
        self.ids = ids
        self.label2idx = (
            dict(label2idx) if label2idx is not None else {lbl: i for i, lbl in enumerate(sorted(set(labels)))}
        )
        self.idx2label = {v: k for k, v in self.label2idx.items()}
        self.labels = [self.label2idx[lbl] for lbl in labels]

    def __len__(self) -> int:
        return len(self.ids)

    def __getitem__(self, idx: int):
        return {"text": f"s{self.ids[idx]}", "label": torch.tensor(self.labels[idx], dtype=torch.long)}


def _token_dataset(ids: list[int], label2idx: dict[str, int] | None = None) -> TokenDataset:
    sentences = [([f"w{i}", "said"], ["B-PER" if i % 2 == 0 else "B-ORG", "O"]) for i in ids]
    return TokenDataset(sentences, label2idx=label2idx)


def _sentence_dataset(ids: list[int], label2idx: dict[str, int] | None = None) -> _SentenceDataset:
    return _SentenceDataset(ids, ["pos" if i % 2 == 0 else "neg" for i in ids], label2idx=label2idx)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("lang3s.nlp.training.trainer.Embedder", _FakeEmbedder)
    monkeypatch.setattr(IObTrainer, "_precompute_samples", _fake_iob_precompute)
    monkeypatch.setattr(SentenceClassifierTrainer, "_precompute_samples", _fake_clf_precompute)
    monkeypatch.setattr(IObTrainer, "_create_clf", lambda self: _RecordingHead(self.num_labels))
    monkeypatch.setattr(SentenceClassifierTrainer, "_create_clf", lambda self: _RecordingHead(self.num_labels))
    monkeypatch.setattr(IObTrainer, "save_model", lambda self, task: None)
    monkeypatch.setattr(SentenceClassifierTrainer, "save_model", lambda self, task: None)


KINDS = ["iob", "clf"]


def _dataset(kind: str, ids: list[int], label2idx: dict[str, int] | None = None) -> Lang3sDataset:
    return _token_dataset(ids, label2idx) if kind == "iob" else _sentence_dataset(ids, label2idx)


def _make_trainer(kind: str, train_dataset: Lang3sDataset, val_dataset: Lang3sDataset | None = None, **kwargs: Any):
    common: dict[str, Any] = {
        "name": TASK_NAME,
        "annotation_type": "ENTITY",
        "train_dataset": train_dataset,
        "val_dataset": val_dataset,
        "device": "cpu",
        "batch_size": 8,
        "num_epochs": 1,
        "patience": 5,
        "use_attention": False,
        "use_adapter": False,
        "save_results": False,
    }
    common.update(kwargs)
    if kind == "iob":
        return IObTrainer(**common)
    return SentenceClassifierTrainer(task_type=TaskType.SENTENCE, **common)


def _ids(loader: DataLoader | None) -> list[int]:
    assert loader is not None
    out: list[int] = []
    for batch in loader:
        if "embeddings" in batch:
            out.extend(int(round(float(v))) for v in batch["embeddings"][:, 0, 0])
        else:
            out.extend(int(round(float(v))) for v in batch["hidden"][:, 0])
    return out


def _spy_eval(trainer) -> list[set[int]]:
    """Wrap ``eval_one_epoch`` on the instance and record the set of example ids each call evaluated."""
    calls: list[set[int]] = []
    original = trainer.eval_one_epoch
    head = cast(_RecordingHead, trainer.clf)

    def wrapper(*args: Any, **kwargs: Any):
        start = len(head.eval_ids)
        result = original(*args, **kwargs)
        calls.append(set(head.eval_ids[start:]))
        return result

    trainer.eval_one_epoch = wrapper
    return calls


# --------------------------------------------------------------------------------------------------------------------
# AC1: optional test dataloader; final evaluation after loading the best checkpoint runs on it
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_trainer_exposes_test_dataloader_built_from_given_test_dataset(kind: str) -> None:
    train = _dataset(kind, list(range(40)))
    test = _dataset(kind, list(range(200, 210)), label2idx=train.label2idx)
    trainer = _make_trainer(kind, train, test_dataset=test)

    assert isinstance(trainer.test_dataloader, DataLoader)
    assert sorted(_ids(trainer.test_dataloader)) == list(range(200, 210))


@pytest.mark.parametrize("kind", KINDS)
def test_eval_one_epoch_accepts_a_dataloader_and_defaults_to_validation(kind: str) -> None:
    trainer = _make_trainer(kind, _dataset(kind, list(range(40))))
    head = cast(_RecordingHead, trainer.clf)

    trainer.eval_one_epoch()
    assert set(head.eval_ids) == set(_ids(trainer.val_dataloader))

    head.eval_ids.clear()
    trainer.eval_one_epoch(dataloader=trainer.test_dataloader)
    assert set(head.eval_ids) == set(_ids(trainer.test_dataloader))


@pytest.mark.parametrize("kind", KINDS)
def test_final_evaluation_runs_on_test_split_and_epochs_use_validation(kind: str) -> None:
    trainer = _make_trainer(kind, _dataset(kind, list(range(40))), num_epochs=2)
    val_ids = set(_ids(trainer.val_dataloader))
    test_ids = set(_ids(trainer.test_dataloader))
    calls = _spy_eval(trainer)

    trainer.train()

    assert len(calls) == 3  # two per-epoch evaluations plus the final one
    assert calls[:-1] == [val_ids, val_ids], "early stopping / checkpoint choice must use validation"
    assert calls[-1] == test_ids, "final evaluation must run on the held-out test split"
    assert not calls[-1] & val_ids


@pytest.mark.parametrize("kind", KINDS)
def test_final_evaluation_uses_explicit_test_dataset(kind: str) -> None:
    train = _dataset(kind, list(range(40)))
    val = _dataset(kind, list(range(100, 110)), label2idx=train.label2idx)
    test = _dataset(kind, list(range(200, 210)), label2idx=train.label2idx)
    trainer = _make_trainer(kind, train, val, test_dataset=test)
    calls = _spy_eval(trainer)

    trainer.train()

    assert calls[0] == set(range(100, 110))
    assert calls[-1] == set(range(200, 210))


@pytest.mark.parametrize("kind", KINDS)
def test_final_evaluation_falls_back_to_validation_without_test_split(kind: str) -> None:
    trainer = _make_trainer(kind, _dataset(kind, list(range(40))), test_split=0)
    assert trainer.test_dataloader is None
    val_ids = set(_ids(trainer.val_dataloader))
    calls = _spy_eval(trainer)

    trainer.train()

    assert calls[-1] == val_ids


# --------------------------------------------------------------------------------------------------------------------
# AC2: train / validation / test split with a fixed seed, configurable test share, no overlap
# --------------------------------------------------------------------------------------------------------------------


def _split_ids(trainer) -> tuple[list[int], list[int], list[int]]:
    test = _ids(trainer.test_dataloader) if trainer.test_dataloader is not None else []
    return _ids(trainer.train_dataloader), _ids(trainer.val_dataloader), test


def _assert_disjoint_cover(train: list[int], val: list[int], test: list[int], expected: set[int]) -> None:
    for name, part in (("train", train), ("validation", val), ("test", test)):
        assert len(part) == len(set(part)), f"duplicate example inside {name}"
    assert not set(train) & set(val)
    assert not set(train) & set(test)
    assert not set(val) & set(test)
    assert set(train) | set(val) | set(test) == expected


def test_trainer_params_has_test_split_defaulting_to_ten_percent() -> None:
    assert TrainerParams.model_fields["test_split"].default == 0.1
    params = TrainerParams(name="x", train_data="t", annotation_type="A", test_split=0.3)
    assert params.test_split == 0.3


@pytest.mark.parametrize("module", [train_iob, train_classifier])
def test_cli_exposes_test_split_option(module) -> None:
    assert "test_split" in {p.name for p in module.main.params}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("test_split", "expected_test"), [(None, 4), (0.1, 4), (0.25, 10)])
def test_three_way_split_is_disjoint_and_sized_by_test_split(kind: str, test_split, expected_test: int) -> None:
    kwargs = {} if test_split is None else {"test_split": test_split}
    trainer = _make_trainer(kind, _dataset(kind, list(range(40))), **kwargs)
    train, val, test = _split_ids(trainer)

    _assert_disjoint_cover(train, val, test, set(range(40)))
    assert abs(len(test) - expected_test) <= 1
    assert len(val) >= 1
    assert len(train) >= 1


@pytest.mark.parametrize("kind", KINDS)
def test_given_validation_holds_out_test_from_training_data(kind: str) -> None:
    train_ds = _dataset(kind, list(range(40)))
    val_ds = _dataset(kind, list(range(100, 110)), label2idx=train_ds.label2idx)
    trainer = _make_trainer(kind, train_ds, val_ds, test_split=0.25)
    train, val, test = _split_ids(trainer)

    assert sorted(val) == list(range(100, 110))
    assert set(test) <= set(range(40))
    assert abs(len(test) - 10) <= 1
    _assert_disjoint_cover(train, val, test, set(range(40)) | set(range(100, 110)))


@pytest.mark.parametrize("kind", KINDS)
def test_explicit_test_dataset_is_used_as_is(kind: str) -> None:
    train_ds = _dataset(kind, list(range(40)))
    test_ds = _dataset(kind, list(range(200, 207)), label2idx=train_ds.label2idx)
    trainer = _make_trainer(kind, train_ds, test_dataset=test_ds)
    train, val, test = _split_ids(trainer)

    assert sorted(test) == list(range(200, 207))
    _assert_disjoint_cover(train, val, test, set(range(40)) | set(range(200, 207)))


@pytest.mark.parametrize("kind", KINDS)
def test_zero_test_split_disables_test_split(kind: str) -> None:
    trainer = _make_trainer(kind, _dataset(kind, list(range(40))), test_split=0)
    assert trainer.test_dataloader is None
    train, val, _ = _split_ids(trainer)
    _assert_disjoint_cover(train, val, [], set(range(40)))


@pytest.mark.parametrize("kind", KINDS)
def test_split_is_deterministic_across_constructions(kind: str) -> None:
    first = _make_trainer(kind, _dataset(kind, list(range(40))), test_split=0.2)
    second = _make_trainer(kind, _dataset(kind, list(range(40))), test_split=0.2)

    a_train, a_val, a_test = _split_ids(first)
    b_train, b_val, b_test = _split_ids(second)
    assert sorted(a_train) == sorted(b_train)
    assert sorted(a_val) == sorted(b_val)
    assert sorted(a_test) == sorted(b_test)
    assert a_test, "the test split must not be empty"


def test_classifier_three_way_split_without_stratifiable_labels() -> None:
    # "lonely" has a single example, so a stratified split is impossible.
    ids = list(range(40))
    labels = ["lonely"] + ["pos" if i % 2 == 0 else "neg" for i in ids[1:]]
    trainer = _make_trainer("clf", _SentenceDataset(ids, labels), test_split=0.25)
    train, val, test = _split_ids(trainer)

    _assert_disjoint_cover(train, val, test, set(ids))
    assert abs(len(test) - 10) <= 1


def test_iob_cached_samples_include_test_split_and_are_reused(monkeypatch: pytest.MonkeyPatch) -> None:
    first = cast(IObTrainer, _make_trainer("iob", _dataset("iob", list(range(40)))))
    first_test = sorted(_ids(first.test_dataloader))
    assert first_test
    assert first.cached_samples is not None

    def _fail(self, dataloader):
        raise AssertionError("cached samples should be reused, not recomputed")

    monkeypatch.setattr(IObTrainer, "_precompute_samples", _fail)
    second = _make_trainer("iob", _dataset("iob", list(range(40))), cached_samples=first.cached_samples)

    assert sorted(_ids(second.test_dataloader)) == first_test
    assert sorted(_ids(second.val_dataloader)) == sorted(_ids(first.val_dataloader))
    assert sorted(_ids(second.train_dataloader)) == sorted(_ids(first.train_dataloader))


# --------------------------------------------------------------------------------------------------------------------
# AC3: final results are labelled "test" only when they came from the test split, otherwise "validation"
# --------------------------------------------------------------------------------------------------------------------


def _results_file(tmp_path: Path) -> str:
    files = list(tmp_path.glob(f"{TASK_NAME}-*.txt"))
    assert len(files) == 1
    return files[0].read_text(encoding="utf-8")


@pytest.mark.parametrize("kind", KINDS)
def test_final_results_labelled_test_when_test_split_used(
    kind: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    trainer = _make_trainer(kind, _dataset(kind, list(range(40))), save_results=True)
    assert trainer.test_dataloader is not None
    trainer.train()

    out = capsys.readouterr().out
    assert "FINAL TEST RESULTS" in out
    assert "FINAL VALIDATION RESULTS" not in out
    saved = _results_file(tmp_path)
    assert "FINAL TEST RESULTS" in saved
    assert "FINAL VALIDATION RESULTS" not in saved


@pytest.mark.parametrize("kind", KINDS)
def test_final_results_labelled_validation_without_test_split(
    kind: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    trainer = _make_trainer(kind, _dataset(kind, list(range(40))), test_split=0, save_results=True)
    trainer.train()

    out = capsys.readouterr().out
    assert "FINAL VALIDATION RESULTS" in out
    assert "TEST RESULTS" not in out
    saved = _results_file(tmp_path)
    assert "FINAL VALIDATION RESULTS" in saved
    assert "TEST RESULTS" not in saved


# --------------------------------------------------------------------------------------------------------------------
# Review follow-ups (Phase 5)
# --------------------------------------------------------------------------------------------------------------------

TRAINER_LOGGER = "lang3s.nlp.training.trainer"


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


# C1 (AC2): the test share must be a fraction in [0, 1).


@pytest.mark.parametrize("bad", [10, 1.0, 1.5, -0.1])
def test_trainer_params_rejects_test_split_outside_unit_interval(bad: float) -> None:
    with pytest.raises(ValidationError):
        TrainerParams(name="x", train_data="t", annotation_type="A", test_split=bad)


@pytest.mark.parametrize("good", [0, 0.5])
def test_trainer_params_accepts_test_split_inside_unit_interval(good: float) -> None:
    assert TrainerParams(name="x", train_data="t", annotation_type="A", test_split=good).test_split == good


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("bad", [10, 1.0, 1.5, -0.1])
def test_trainer_rejects_test_split_outside_unit_interval(kind: str, bad: float) -> None:
    with pytest.raises(ValueError):
        _make_trainer(kind, _dataset(kind, list(range(40))), test_split=bad)


# C2 (AC1, AC3): an explicit but empty test dataset means "no test split".


@pytest.mark.parametrize("kind", KINDS)
def test_empty_explicit_test_dataset_falls_back_to_validation(
    kind: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    train = _dataset(kind, list(range(40)))
    empty = _dataset(kind, [], label2idx=train.label2idx)
    trainer = _make_trainer(kind, train, test_dataset=empty, save_results=True)
    assert trainer.test_dataloader is None
    val_ids = set(_ids(trainer.val_dataloader))
    calls = _spy_eval(trainer)

    trainer.train()

    assert calls[-1] == val_ids
    out = capsys.readouterr().out
    assert "FINAL VALIDATION RESULTS" in out
    assert "TEST RESULTS" not in out
    saved = _results_file(tmp_path)
    assert "FINAL VALIDATION RESULTS" in saved
    assert "TEST RESULTS" not in saved


# T1 (AC1): the final evaluation runs with the best checkpoint loaded, not the last epoch's weights.


def _snapshot(module: torch.nn.Module) -> dict[str, torch.Tensor]:
    return {k: v.detach().cpu().clone() for k, v in module.state_dict().items()}


@pytest.mark.parametrize("kind", KINDS)
def test_final_evaluation_uses_best_checkpoint_weights(kind: str) -> None:
    num_epochs = 3
    trainer = _make_trainer(
        kind, _dataset(kind, list(range(40))), num_epochs=num_epochs, patience=10, learning_rate=0.1
    )
    original = trainer.eval_one_epoch
    snapshots: list[dict[str, torch.Tensor]] = []

    def scripted(*args: Any, **kwargs: Any) -> dict[str, Any]:
        snapshots.append(_snapshot(trainer.clf))
        metrics = original(*args, **kwargs)
        if len(snapshots) <= num_epochs:
            # Validation peaks at epoch 1 and is worse afterwards, so epoch 1 is the best checkpoint.
            best = len(snapshots) == 1
            if kind == "iob":
                metrics["span_f1"] = metrics["token_f1"] = 1.0 if best else 0.0
            else:
                metrics["macro_f1"] = 1.0 if best else 0.0
        return metrics

    trainer.eval_one_epoch = scripted
    trainer.train()

    assert len(snapshots) == num_epochs + 1, "early stopping must not trigger before the last epoch"
    epoch1, last_epoch, final = snapshots[0], snapshots[num_epochs - 1], snapshots[-1]
    assert any(not torch.equal(epoch1[k], last_epoch[k]) for k in epoch1), "weights must change between epochs"
    for key, value in epoch1.items():
        assert torch.equal(final[key], value), f"final evaluation must use the epoch-1 checkpoint ({key})"


# T2 (AC1): the final loss is averaged over the batches of the loader it evaluated.


class _IdLossHead(_RecordingHead):
    """In eval mode the loss of a batch is the mean example id in it, so the expected average is computable."""

    def forward(self, hidden, labels=None, mask=None, return_logits: bool = False):
        logits, loss = super().forward(hidden, labels=labels, mask=mask, return_logits=return_logits)
        if not self.training:
            ids = hidden[:, 0, 0] if hidden.ndim == 3 else hidden[:, 0]
            loss = ids.mean()
        return logits, loss


@pytest.mark.parametrize("kind", KINDS)
def test_final_loss_is_mean_over_test_loader_batches(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    cls = IObTrainer if kind == "iob" else SentenceClassifierTrainer
    monkeypatch.setattr(cls, "_create_clf", lambda self: _IdLossHead(self.num_labels))
    train = _dataset(kind, list(range(40)))
    val = _dataset(kind, list(range(100, 103)), label2idx=train.label2idx)  # 1 batch of 8
    test = _dataset(kind, list(range(200, 209)), label2idx=train.label2idx)  # 2 batches of 8
    trainer = _make_trainer(kind, train, val, test_dataset=test)
    assert trainer.test_dataloader is not None
    assert len(trainer.val_dataloader) == 1
    assert len(trainer.test_dataloader) == 2

    batch_means = []
    for batch in trainer.test_dataloader:
        ids = batch["embeddings"][:, 0, 0] if "embeddings" in batch else batch["hidden"][:, 0]
        batch_means.append(float(ids.mean()))
    expected = sum(batch_means) / len(batch_means)

    results: list[dict[str, Any]] = []
    original = trainer.eval_one_epoch

    def spy(*args: Any, **kwargs: Any) -> dict[str, Any]:
        metrics = original(*args, **kwargs)
        results.append(metrics)
        return metrics

    trainer.eval_one_epoch = spy
    trainer.train()

    assert results[-1]["loss"] == pytest.approx(expected)


# T3 (AC2, AC3): tiny datasets.


@pytest.mark.parametrize("kind", KINDS)
def test_tiny_dataset_has_no_test_split_and_reports_validation(
    kind: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    trainer = _make_trainer(kind, _dataset(kind, list(range(5))), save_results=True)
    assert trainer.test_dataloader is None
    train, val, _ = _split_ids(trainer)
    _assert_disjoint_cover(train, val, [], set(range(5)))

    trainer.train()

    out = capsys.readouterr().out
    assert "FINAL VALIDATION RESULTS" in out
    assert "TEST RESULTS" not in out
    saved = _results_file(tmp_path)
    assert "FINAL VALIDATION RESULTS" in saved
    assert "TEST RESULTS" not in saved


@pytest.mark.parametrize("kind", KINDS)
def test_large_split_shares_still_leave_a_training_example(kind: str) -> None:
    trainer = _make_trainer(kind, _dataset(kind, list(range(3))), validation_split=0.5, test_split=0.5)
    train, val, test = _split_ids(trainer)

    _assert_disjoint_cover(train, val, test, set(range(3)))
    assert len(train) >= 1
    assert len(val) >= 1


# T4 / D2 (AC2): stratification falls back when the split is smaller than the number of classes.


def _four_class_dataset() -> _SentenceDataset:
    classes = ["a", "b", "c", "d"]
    ids = list(range(20))
    return _SentenceDataset(ids, [classes[i % 4] for i in ids])


def test_classifier_split_smaller_than_class_count_falls_back(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        trainer = _make_trainer("clf", _four_class_dataset(), test_split=0.1)
    train, val, test = _split_ids(trainer)

    _assert_disjoint_cover(train, val, test, set(range(20)))
    assert len(test) == 2
    assert any("stratif" in msg.lower() for msg in _warnings(caplog)), "the fallback must be logged"


def test_stratification_fallback_warning_names_split_smaller_than_class_count(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        _make_trainer("clf", _four_class_dataset(), test_split=0.1)

    fallbacks = [msg for msg in _warnings(caplog) if "stratif" in msg.lower()]
    assert fallbacks
    reasons = ("small", "fewer", "less than", "number of classes", "too few")

    def names_cause(msg: str) -> bool:
        low = msg.lower()
        return "split" in low and "class" in low and any(r in low for r in reasons)

    assert any(names_cause(msg) for msg in fallbacks), fallbacks


# D1 (AC2): asking for a test split the data cannot supply is logged.


@pytest.mark.parametrize("kind", KINDS)
def test_warns_when_data_too_small_for_requested_test_split(kind: str, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        trainer = _make_trainer(kind, _dataset(kind, list(range(5))), test_split=0.1)
    assert trainer.test_dataloader is None
    assert any("test" in msg.lower() for msg in _warnings(caplog)), _warnings(caplog)


@pytest.mark.parametrize("kind", KINDS)
def test_no_test_split_warning_when_test_split_disabled(kind: str, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        _make_trainer(kind, _dataset(kind, list(range(5))), test_split=0)
    assert not any("test" in msg.lower() for msg in _warnings(caplog)), _warnings(caplog)


# T5 (AC2): auto-config trials forward a non-default test_split to the trainer.


class _RecorderTrainer:
    calls: list[dict[str, Any]] = []

    def __init__(self, **kwargs: Any):
        type(self).calls.append(kwargs)
        self.cached_samples = None

    def train(self) -> None:
        pass

    def eval_one_epoch(self, dataloader: DataLoader | None = None) -> dict[str, Any]:
        return {"span_f1": 0.5, "macro_f1": 0.5}


def test_iob_run_trial_forwards_test_split(monkeypatch: pytest.MonkeyPatch) -> None:
    _RecorderTrainer.calls = []
    monkeypatch.setattr(train_iob, "IObTrainer", _RecorderTrainer)
    monkeypatch.setattr(train_iob, "cache", None)
    cfg = {"lr": 1e-4, "heads": 2, "dropout": 0.1, "lora_rank": 4, "dora_rank": 8, "radius": 2}

    train_iob.run_trial(cfg, 1, {"test_split": 0.3}, _token_dataset(list(range(10))), None)

    assert _RecorderTrainer.calls[0]["test_split"] == 0.3
    assert _RecorderTrainer.calls[0]["is_trial"] is True


def test_classifier_run_trial_forwards_test_split(monkeypatch: pytest.MonkeyPatch) -> None:
    _RecorderTrainer.calls = []
    monkeypatch.setattr(train_classifier, "SentenceClassifierTrainer", _RecorderTrainer)
    cfg = {"lr": 1e-4, "num_attention_heads": 2, "dropout": 0.1, "lora_rank": 4, "dora_rank": 8, "use_attention": True}

    train_classifier.run_trial(cfg, 1, {"test_split": 0.3}, TaskType.SENTENCE, _sentence_dataset(list(range(10))), None)

    assert _RecorderTrainer.calls[0]["test_split"] == 0.3
    assert _RecorderTrainer.calls[0]["is_trial"] is True


# D4 (AC2): trials carve out the test split (so splits match the final run) but never embed it.


def _record_precompute(monkeypatch: pytest.MonkeyPatch, kind: str) -> list[list[int]]:
    cls = IObTrainer if kind == "iob" else SentenceClassifierTrainer
    fake = _fake_iob_precompute if kind == "iob" else _fake_clf_precompute
    seen: list[list[int]] = []

    def recording(self, dataloader: DataLoader) -> list[dict[str, Any]]:
        samples = fake(self, dataloader)
        if kind == "iob":
            seen.append([int(round(float(s["embeddings"][0, 0]))) for s in samples])
        else:
            seen.append([int(round(float(s["hidden"][0]))) for s in samples])
        return samples

    monkeypatch.setattr(cls, "_precompute_samples", recording)
    return seen


@pytest.mark.parametrize("kind", KINDS)
def test_trial_does_not_precompute_test_split(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    final = _make_trainer(kind, _dataset(kind, list(range(40))))
    final_train, final_val, final_test = (sorted(part) for part in _split_ids(final))
    assert final_test

    seen = _record_precompute(monkeypatch, kind)
    trial = _make_trainer(kind, _dataset(kind, list(range(40))), is_trial=True)

    assert trial.test_dataloader is None
    assert len(seen) == 2, "a trial must precompute only the train and validation splits"
    assert sorted(id_ for call in seen for id_ in call) == sorted(final_train + final_val)
    assert not set(id_ for call in seen for id_ in call) & set(final_test)
    assert sorted(_ids(trial.train_dataloader)) == final_train
    assert sorted(_ids(trial.val_dataloader)) == final_val

    trial.train()  # trials skip the final evaluation, so no test loader is needed


def test_iob_trial_cached_samples_are_reusable_by_later_trials(monkeypatch: pytest.MonkeyPatch) -> None:
    first = cast(IObTrainer, _make_trainer("iob", _dataset("iob", list(range(40))), is_trial=True))
    assert first.cached_samples is not None
    first_train = sorted(_ids(first.train_dataloader))
    first_val = sorted(_ids(first.val_dataloader))

    def _fail(self, dataloader):
        raise AssertionError("cached samples should be reused, not recomputed")

    monkeypatch.setattr(IObTrainer, "_precompute_samples", _fail)
    second = _make_trainer("iob", _dataset("iob", list(range(40))), is_trial=True, cached_samples=first.cached_samples)

    assert second.test_dataloader is None
    assert sorted(_ids(second.train_dataloader)) == first_train
    assert sorted(_ids(second.val_dataloader)) == first_val
    second.train()
