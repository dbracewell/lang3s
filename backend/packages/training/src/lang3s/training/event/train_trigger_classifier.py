"""Prototype ML event trigger classifier trained on Lang3s frozen token embeddings.

Trains a ``TokenClassificationHead`` (via ``IObTrainer``) on FrameNet 1.7 sentences
mapped directly onto the leaf categories in ``verb_ontology.json``, evaluates on a
held-out document split, and prints a side-by-side comparison against the current
rule-based ``event_extraction_step`` on polysemous probe sentences.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import click
import spacy
import torch

from lang3s.core import config
from lang3s.nlp.embedding import Embedder
from lang3s.nlp.pipeline.event import event_extraction_step
from lang3s.nlp.pipeline.heavy_tagger.task import Task, repair_bio_seq
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.pipeline.typedefs import PipelineDocument
from lang3s.nlp.schema import AnnotationTypes, Document
from lang3s.nlp.training.iob import IObTrainer, TokenDataset

from .dataset import build_framenet_dataset, read_conll, write_conll

DEFAULT_PROBE_SENTENCES: list[str] = [
    "She had a car for five years.",
    "She had a baby girl last Tuesday.",
    "She had already left the building before the storm started.",
    "He made a bold decision to resign from the board.",
    "The company built a new factory in Austin.",
    "Police launched an investigation into the fraud.",
    "The senate approved the agreement after hours of discussion.",
    "He did his homework and went to sleep.",
    "Apple bought the startup for two billion dollars.",
    "Soldiers defended the bridge during the attack.",
    "Trump is fuming over the elevation of Stephen Miller to be his chief of staff.",
]


class _PrototypeIObTrainer(IObTrainer):
    """IObTrainer subclass supporting saving to ``config.adapters_dir`` and/or a custom output dir."""

    def __init__(
        self,
        *,
        output_dir: Path | None = None,
        save_adapter: bool = False,
        **kwargs: Any,
    ) -> None:
        self._output_dir = output_dir
        self._save_adapter = save_adapter
        super().__init__(**kwargs)

    def save_model(self, task: Task) -> None:
        if self._save_adapter:
            super().save_model(task)
        if self._output_dir is not None:
            adapter_dir = self._output_dir / self.name
            adapter_dir.mkdir(parents=True, exist_ok=True)
            torch.save(self.best_model, adapter_dir / f"{self.name}_head.pt")
            with open(adapter_dir / f"{self.name}.config.json", "w", encoding="utf-8") as fp:
                json.dump(task.model_dump(), fp, indent=2)
            click.echo(f"Saved adapter head and config to {adapter_dir}")


def _extract_rule_based_triggers(sentences: list[str]) -> list[list[tuple[str, str]]]:
    """Run the current rule-based event_extraction_step on probe sentences."""
    docs = [
        Document.create_text_document(
            document_id=f"probe-{idx}",
            document_title=f"probe-{idx}",
            document_metadata={"language": "en"},
            text_content=text,
        )
        for idx, text in enumerate(sentences)
    ]
    core_nlp("en", docs)
    pipeline_docs = [PipelineDocument(document=doc, embedding=None) for doc in docs]  # type: ignore[arg-type]
    event_extraction_step(pipeline_docs, None)

    results: list[list[tuple[str, str]]] = []
    for doc in docs:
        if doc.text is None:
            results.append([])
            continue
        events = [
            (ann.content, ann.value)
            for ann in doc.text.annotations
            if ann.type_ == AnnotationTypes.EVENT
        ]
        results.append(events)
    return results


def _predict_ml_triggers(
    trainer: IObTrainer,
    sentences: list[str],
    min_confidence: float = 0.35,
) -> list[list[tuple[str, str, float]]]:
    """Predict ontology-leaf event triggers on raw sentences using the trained head."""
    nlp = spacy.blank("en")
    tokenized = [[tok.text for tok in nlp.make_doc(s) if not tok.is_space] for s in sentences]

    embedder = Embedder()
    emb_result = embedder(tokenized, is_split_into_words=True)
    padded_emb, padded_mask = emb_result.padded_token_embeddings_with_mask()

    emb_t = torch.from_numpy(padded_emb).type(torch.float32).to(trainer.device)
    mask_t = torch.from_numpy(padded_mask).type(torch.bool).to(trainer.device)

    if trainer.best_model is not None:
        trainer.clf.load_state_dict(trainer.best_model)
    trainer.clf.eval()

    with torch.inference_mode():
        logits = trainer.clf(hidden=emb_t, mask=mask_t, return_logits=True)
        probs = torch.softmax(logits, dim=-1)
        conf_vals, pred_ids = probs.max(dim=-1)

    pred_ids_list = pred_ids.cpu().tolist()
    conf_list = conf_vals.cpu().tolist()

    results: list[list[tuple[str, str, float]]] = []
    for b, (tokens, mapping) in enumerate(zip(tokenized, emb_result.mapping, strict=True)):
        word_labels: list[str] = []
        word_confs: list[float] = []
        prev_wid: int | None = None
        for sub_idx, wid in enumerate(mapping.word_ids):
            if wid is None or wid == prev_wid:
                continue
            lbl = trainer.idx2label[pred_ids_list[b][sub_idx]]
            conf = float(conf_list[b][sub_idx])
            if lbl != "O" and conf < min_confidence:
                lbl = "O"
            word_labels.append(lbl)
            word_confs.append(conf)
            prev_wid = wid

        repaired = repair_bio_seq(word_labels)
        spans: list[tuple[str, str, float]] = []
        idx = 0
        while idx < len(repaired):
            tag = repaired[idx]
            if tag.startswith("B-"):
                leaf = tag[2:]
                end = idx + 1
                while end < len(repaired) and repaired[end] == f"I-{leaf}":
                    end += 1
                span_text = " ".join(tokens[idx:end])
                span_conf = sum(word_confs[idx:end]) / max(1, end - idx)
                spans.append((span_text, leaf, span_conf))
                idx = end
            else:
                idx += 1
        results.append(spans)
    return results


def _bio_to_spans(labels: list[str]) -> set[tuple[int, int, str]]:
    """Convert a repaired BIO label sequence into ``(start, end, leaf)`` spans."""
    spans: set[tuple[int, int, str]] = set()
    idx = 0
    while idx < len(labels):
        tag = labels[idx]
        if tag.startswith("B-"):
            leaf = tag[2:]
            end = idx + 1
            while end < len(labels) and labels[end] == f"I-{leaf}":
                end += 1
            spans.add((idx, end, leaf))
            idx = end
        else:
            idx += 1
    return spans


def _print_per_leaf_report(trainer: IObTrainer) -> None:
    """Evaluate the trained head on the test split and print per-leaf Span P/R/F1."""
    dataloader = getattr(trainer, "test_dataloader", None) or trainer.val_dataloader
    if dataloader is None:
        return

    if trainer.best_model is not None:
        trainer.clf.load_state_dict(trainer.best_model)
    trainer.clf.eval()

    tp: Counter[str] = Counter()
    fp: Counter[str] = Counter()
    fn: Counter[str] = Counter()

    with torch.inference_mode():
        for batch in dataloader:
            emb = batch["embeddings"].to(trainer.device)
            mask = batch["mask"].to(trainer.device)
            logits = trainer.clf(hidden=emb, mask=mask, return_logits=True)
            pred_ids = logits.argmax(dim=-1).cpu().tolist()

            for b, (word_ids, gold_seq) in enumerate(zip(batch["word_ids"], batch["label"], strict=True)):
                pred_seq: list[str] = []
                prev_wid: int | None = None
                for tid, wid in enumerate(word_ids):
                    if wid is None or wid == prev_wid:
                        continue
                    pred_seq.append(trainer.idx2label[pred_ids[b][tid]])
                    prev_wid = wid

                gold_spans = _bio_to_spans(repair_bio_seq(gold_seq))
                pred_spans = _bio_to_spans(repair_bio_seq(pred_seq))
                for span in gold_spans & pred_spans:
                    tp[span[2]] += 1
                for span in pred_spans - gold_spans:
                    fp[span[2]] += 1
                for span in gold_spans - pred_spans:
                    fn[span[2]] += 1

    rows: list[tuple[str, int, float, float, float]] = []
    for leaf in sorted(set(tp) | set(fp) | set(fn)):
        support = tp[leaf] + fn[leaf]
        prec = tp[leaf] / (tp[leaf] + fp[leaf]) if (tp[leaf] + fp[leaf]) else 0.0
        rec = tp[leaf] / support if support else 0.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
        rows.append((leaf, support, prec, rec, f1))

    rows.sort(key=lambda r: (r[4], -r[1]))
    click.echo("\n=== PER-LEAF TEST SPAN F1 (sorted lowest -> highest) ===")
    click.echo(f"{'Leaf':32s} {'Sup':>4s} {'P':>6s} {'R':>6s} {'F1':>6s}")
    for leaf, sup, prec, rec, f1 in rows:
        click.echo(f"{leaf:32s} {sup:4d} {prec:6.3f} {rec:6.3f} {f1:6.3f}")


@click.command("event-trigger-train")
@click.option(
    "--name",
    type=str,
    default="event_trigger",
    show_default=True,
    help="Adapter/task name used when saving the HeavyTagger head.",
)
@click.option(
    "--annotation-type",
    type=str,
    default="event_trigger",
    show_default=True,
    help="Annotation type emitted by HeavyTagger when this adapter runs.",
)
@click.option(
    "--save-adapter/--no-save-adapter",
    default=False,
    show_default=True,
    help="Save the trained head into config.adapters_dir/<name> for HeavyTagger auto-discovery.",
)
@click.option(
    "--epochs",
    type=int,
    default=20,
    show_default=True,
    help="Maximum training epochs.",
)
@click.option(
    "--patience",
    type=int,
    default=4,
    show_default=True,
    help="Early stopping patience on validation F1.",
)
@click.option(
    "--batch-size",
    type=int,
    default=32,
    show_default=True,
    help="Training batch size.",
)
@click.option(
    "--lr",
    type=float,
    default=3e-4,
    show_default=True,
    help="AdamW learning rate.",
)
@click.option(
    "--supplement-rare-leaves",
    type=int,
    default=50,
    show_default=True,
    help="Minimum triggers per ontology leaf in train split (topped up from FrameNet exemplars; 0 disables).",
)
@click.option(
    "--device",
    type=str,
    default=None,
    help="Torch device for training (defaults to config.training_device, or mps/cuda if available).",
)
@click.option(
    "--output-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Optional directory to save prototype head weights, config, and CoNLL splits.",
)
@click.option(
    "--ontology-path",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Optional path to an alternate verb_ontology.json to train and evaluate against.",
)
@click.option(
    "--filter-eventive-nouns/--no-filter-eventive-nouns",
    default=True,
    show_default=True,
    help="Filter FrameNet .n targets through WordNet to exclude concrete/role nouns.",
)
@click.option(
    "--extra-conll",
    "extra_conll_paths",
    type=click.Path(exists=True, path_type=Path),
    multiple=True,
    help="Additional CoNLL file(s) (e.g. from event-distill-llm) to append to the training split only.",
)
@click.option(
    "--show-per-leaf/--no-show-per-leaf",
    default=True,
    show_default=True,
    help="Print per-leaf Span P/R/F1 breakdown on the held-out test split.",
)
@click.option(
    "--min-confidence",
    type=float,
    default=0.35,
    show_default=True,
    help="Minimum softmax probability for reporting ML triggers on probe sentences.",
)
def event_trigger_train_cli(
    name: str,
    annotation_type: str,
    save_adapter: bool,
    epochs: int,
    patience: int,
    batch_size: int,
    lr: float,
    supplement_rare_leaves: int,
    device: str | None,
    output_dir: Path | None,
    ontology_path: Path | None,
    filter_eventive_nouns: bool,
    extra_conll_paths: tuple[Path, ...],
    show_per_leaf: bool,
    min_confidence: float,
) -> None:
    """Train a prototype event-trigger classifier on frozen embeddings and compare with rules."""
    resolved_device = device or config.training_device
    click.echo(
        f"Building FrameNet 1.7 -> verb_ontology.json dataset "
        f"(supplement_rare_leaves={supplement_rare_leaves}, filter_eventive_nouns={filter_eventive_nouns})..."
    )
    splits = build_framenet_dataset(
        ontology_path=ontology_path,
        filter_eventive_nouns=filter_eventive_nouns,
        supplement_rare_leaves=supplement_rare_leaves,
    )

    valid_bio = {"O"} | {f"{p}-{leaf}" for leaf in splits.leaves for p in ("B", "I")}
    extra_count = 0
    for conll_path in extra_conll_paths:
        loaded = read_conll(conll_path)
        for tokens, labels in loaded:
            cleaned = [lbl if lbl in valid_bio else "O" for lbl in labels]
            splits.train.append((tokens, cleaned))
            extra_count += 1
    if extra_count:
        click.echo(f"Appended {extra_count} extra CoNLL sentences to train split.")

    click.echo(
        f"Dataset ready: train={len(splits.train)} sents ({sum(splits.train_leaf_counts.values())} triggers, "
        f"{len(splits.train_leaf_counts)}/{len(splits.leaves)} leaves), "
        f"val={len(splits.val)} sents ({sum(splits.val_leaf_counts.values())} triggers), "
        f"test={len(splits.test)} sents ({sum(splits.test_leaf_counts.values())} triggers)"
    )

    if output_dir is not None:
        write_conll(splits.train, output_dir / "train.conll")
        write_conll(splits.val, output_dir / "val.conll")
        write_conll(splits.test, output_dir / "test.conll")

    # Build a shared label vocabulary covering all ontology leaves so val/test never see unknown labels.
    label2idx: dict[str, int] = {"O": 0}
    for leaf in splits.leaves:
        label2idx[f"B-{leaf}"] = len(label2idx)
        label2idx[f"I-{leaf}"] = len(label2idx)

    train_ds = TokenDataset(splits.train, label2idx=label2idx)
    val_ds = TokenDataset(splits.val, label2idx=label2idx)
    test_ds = TokenDataset(splits.test, label2idx=label2idx)

    click.echo(f"Training TokenClassificationHead on frozen embeddings (device={resolved_device})...")
    trainer = _PrototypeIObTrainer(
        name=name,
        annotation_type=annotation_type,
        lang="en",
        train_dataset=train_ds,
        val_dataset=val_ds,
        test_dataset=test_ds,
        validation_split=0.0,
        test_split=0.0,
        num_epochs=epochs,
        patience=patience,
        batch_size=batch_size,
        learning_rate=lr,
        device=resolved_device,
        use_adapter=True,
        use_attention=True,
        num_attention_heads=4,
        window_radius=3,
        lora_rank=8,
        dora_rank=16,
        dropout=0.15,
        use_class_weights=False,
        save_results=output_dir is not None or save_adapter,
        output_dir=output_dir,
        save_adapter=save_adapter,
    )
    trainer.train()

    if show_per_leaf:
        _print_per_leaf_report(trainer)

    click.echo("\n=== SIDE-BY-SIDE PROBE COMPARISON (RULE-BASED vs. FROZEN-EMBEDDING ML) ===")
    rule_results = _extract_rule_based_triggers(DEFAULT_PROBE_SENTENCES)
    ml_results = _predict_ml_triggers(trainer, DEFAULT_PROBE_SENTENCES, min_confidence=min_confidence)

    for sent, rule_ev, ml_ev in zip(DEFAULT_PROBE_SENTENCES, rule_results, ml_results, strict=True):
        click.echo(f"\nSentence: {sent}")
        rule_str = ", ".join(f"{tok} -> {etype}" for tok, etype in rule_ev) or "(none)"
        ml_str = ", ".join(f"{tok} -> {leaf} ({conf:.2f})" for tok, leaf, conf in ml_ev) or "(none)"
        click.echo(f"  Rules: {rule_str}")
        click.echo(f"  ML:    {ml_str}")


if __name__ == "__main__":
    event_trigger_train_cli()
