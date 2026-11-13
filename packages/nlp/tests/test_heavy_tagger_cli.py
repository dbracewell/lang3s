import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import torch
from click.testing import CliRunner

from lang3s.nlp.pipeline.heavy_tagger import iob, sentenceclf, train_classifier, train_iob
from lang3s.nlp.pipeline.heavy_tagger.typedefs import TaskType


def test_train_iob_cli_help():
    runner = CliRunner()
    result = runner.invoke(train_iob.main, ["--help"])
    assert result.exit_code == 0
    assert "--train-data" in result.output
    assert "--auto-config" in result.output
    assert "--use-class-weights" in result.output


def test_train_classifier_cli_help():
    runner = CliRunner()
    result = runner.invoke(train_classifier.main, ["--help"])
    assert result.exit_code == 0
    assert "--train-data" in result.output
    assert "--multilabel" in result.output
    assert "--val-split" in result.output
    assert "--auto-config" in result.output


def test_read_jsonl_preserves_multilabel_lists(tmp_path: Path):
    jsonl_path = tmp_path / "data.jsonl"
    rows = [
        {"text": "hello world", "label": ["greet", "casual"]},
        {"text": "bye", "label": 1},
    ]
    jsonl_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    sentences, labels = train_classifier.read_jsonl(str(jsonl_path))
    assert sentences == ["hello world", "bye"]
    assert labels == [["greet", "casual"], "1"]


def test_token_dataset_shares_label2idx():
    train_ds = iob.TokenDataset([(["John", "lives"], ["B-PER", "O"])])
    val_ds = iob.TokenDataset([(["lives"], ["O"])], label2idx=train_ds.label2idx)

    assert val_ds.label2idx == train_ds.label2idx
    assert val_ds.idx2label == train_ds.idx2label


def test_sentence_classification_dataset_shares_label2idx(tmp_path: Path):
    train_path = tmp_path / "train.jsonl"
    val_path = tmp_path / "val.jsonl"
    train_path.write_text(
        json.dumps({"text": "a", "label": ["x", "y"]}) + "\n" + json.dumps({"text": "b", "label": ["y"]}) + "\n",
        encoding="utf-8",
    )
    val_path.write_text(json.dumps({"text": "c", "label": ["y"]}) + "\n", encoding="utf-8")

    train_ds = train_classifier.SentenceClassificationDataset(
        path=str(train_path),
        task_type=TaskType.SENTENCE_MULTILABEL,
        data_format="json",
        label="label",
        text="text",
    )
    val_ds = train_classifier.SentenceClassificationDataset(
        path=str(val_path),
        task_type=TaskType.SENTENCE_MULTILABEL,
        data_format="json",
        label="label",
        text="text",
        label2idx=train_ds.label2idx,
    )

    assert val_ds.label2idx == train_ds.label2idx
    assert torch.equal(val_ds[0]["label"], torch.tensor([0.0, 1.0]))


class _FakeEmbedder:
    def __call__(self, texts, is_split_into_words: bool = False):
        bsz = len(texts)
        if is_split_into_words:
            max_t = max(len(t) for t in texts)
            emb = np.ones((bsz, max_t, 4), dtype=np.float32)
            mask = np.zeros((bsz, max_t), dtype=bool)
            mapping = []
            for i, sent in enumerate(texts):
                mask[i, : len(sent)] = True
                mapping.append(SimpleNamespace(word_ids=list(range(len(sent)))))
            return SimpleNamespace(
                padded_token_embeddings_with_mask=lambda: (emb, mask),
                mapping=mapping,
            )
        return SimpleNamespace(
            sentence_embeddings=[np.ones((4,), dtype=np.float32) for _ in texts],
            padded_token_embeddings_with_mask=lambda: (
                np.ones((bsz, 3, 4), dtype=np.float32),
                np.ones((bsz, 3), dtype=bool),
            ),
        )


def test_iob_trainer_prepare_data_handles_missing_synthesized_i_label(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("lang3s.nlp.pipeline.heavy_tagger.trainer.Embedder", lambda: _FakeEmbedder())
    monkeypatch.setattr(
        "lang3s.nlp.pipeline.heavy_tagger.iob.TokenClassificationHead",
        lambda **kw: torch.nn.Linear(4, kw["num_labels"]),
    )

    # Train sentences only contain B-PER and O, while TokenDataset synthesizes I-PER in label2idx.
    train_ds = iob.TokenDataset(
        [
            (["Alice", "ran"], ["B-PER", "O"]),
            (["Bob", "walked"], ["B-PER", "O"]),
            (["Carol", "jumped"], ["B-PER", "O"]),
            (["Dave", "sat"], ["B-PER", "O"]),
        ]
    )
    trainer = iob.IObTrainer(
        name="test_iob",
        annotation_type="ner",
        train_dataset=train_ds,
        val_dataset=None,
        train_data="unused",
        device="cpu",
        batch_size=2,
        num_epochs=0,
        use_attention=False,
        use_adapter=False,
    )
    assert trainer.weights.shape[0] == len(train_ds.label2idx)
    assert trainer.weights.shape[0] == trainer.num_labels
    batch = next(iter(trainer.train_dataloader))
    assert "embeddings" in batch and "labels" in batch and "mask" in batch


def test_sentence_trainer_stratify_fallback_on_singleton_class(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr("lang3s.nlp.pipeline.heavy_tagger.trainer.Embedder", lambda: _FakeEmbedder())
    monkeypatch.setattr(
        "lang3s.nlp.pipeline.heavy_tagger.sentenceclf.SentenceClassificationHead",
        lambda **kw: torch.nn.Linear(4, kw["num_labels"]),
    )

    data_path = tmp_path / "clf.jsonl"
    rows = [
        {"text": "t1", "label": "a"},
        {"text": "t2", "label": "a"},
        {"text": "t3", "label": "a"},
        {"text": "t4", "label": "b"},  # singleton class -> train_test_split(stratify=...) would raise without fallback
    ]
    data_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    ds = train_classifier.SentenceClassificationDataset(
        path=str(data_path),
        task_type=TaskType.SENTENCE,
        data_format="json",
        label="label",
        text="text",
    )
    trainer = sentenceclf.SentenceClassifierTrainer(
        name="test_clf",
        annotation_type="clf",
        task_type=TaskType.SENTENCE,
        train_dataset=ds,
        val_dataset=None,
        train_data=str(data_path),
        device="cpu",
        batch_size=2,
        validation_split=0.25,
        use_attention=False,
        use_adapter=False,
    )
    assert len(trainer.train_dataloader) > 0
    assert len(trainer.val_dataloader) > 0
