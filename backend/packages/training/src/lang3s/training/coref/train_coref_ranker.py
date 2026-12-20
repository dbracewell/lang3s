"""Train the coreference ranker (``FastCorefRanker``) on the examples the hybrid neural semantic pass scores.

Reads OntoGUM ``.conll``, WikiCoref ``.v4_gold_conll`` and inline-tagged JSONL corpora (see ``coref_corpora``), splits
them by document with ``--seed``, and runs every document through the ``lang3s.nlp`` steps that run before coref at
inference (spaCy tokenization, embedding, heavy tagger, NER). Each document's mentions come from
``extract_sieve_mentions``, the ``sieve`` stage runs on a ``CorefState`` (``run_sieve_stage``), and the examples come
from the shared ``iter_anaphor_examples`` and ``batch_anaphor_examples``, so training and inference examples cannot
drift. Gold mentions align to the sieve mentions by head token, including non-entity noun phrases; a candidate cluster
is a gold antecedent when it holds a mention of the anaphor's gold cluster, else the anaphor is trained toward the
dummy. Each training document gives two examples: the post-sieve one, and a pre-sieve one from a ``CorefState`` over the
same mentions in which every mention is its own cluster, so the ranker also learns from the anaphors the sieves resolve.
Dev evaluation, threshold calibration and epoch selection use only the post-sieve dev examples, which is what the neural
pass scores at inference. ``--no-antecedent-weight`` (default 1.0) multiplies the loss of each training anaphor whose
gold answer is no antecedent. The model is the version-2 ranker (determiner, number and head-embedding features), and
each anaphor's no-antecedent option is scored by its own ``no_antecedent_scores`` row instead of a global dummy score.
The checkpoint is written atomically with the keys ``lang3s.nlp.pipeline.coref.ranker.load_ranker`` reads,
``"example_format": "hybrid-v1"``, ``"feature_version": 2`` and ``"meta_dim"``, next to ``<output>.metrics.json`` with
the dev antecedent accuracy (overall, per source, gender and anaphor kind) and the aligned and dropped gold mentions per
kind.

Most dev anaphors have no antecedent, so accuracy alone rewards a ranker that never links. After each epoch the trainer
builds the dev ``link_records`` and picks, with ``choose_threshold`` (see ``link_metrics``), the lowest margin threshold
whose link precision reaches ``--target-precision`` (default 0.8). The epoch with the highest link F1 at its threshold
is saved (ties: the earliest; when no epoch reaches the target, the last epoch). Its weights are restored before the
final evaluation, so every reported number describes the saved model. The checkpoint records that threshold as
``"merge_threshold"`` (``None`` when no epoch reached the target, which makes ``HybridCorefPipeline.load`` drop the
``neural`` stage), and the metrics add ``link_metrics`` (overall and per kind, at the threshold or 0.0 without one),
``epochs`` (each epoch's threshold and link F1), ``saved_epoch``, ``merge_threshold`` and ``target_precision``, plus
``no_antecedent_weight`` and ``training_anaphors`` (the pre-sieve and post-sieve training anaphors and how many of them
have a gold antecedent). Each document's features are cached under ``--cache-dir`` (see ``feature_cache``) unless
``--no-cache`` is given::

    python -m lang3s.training.coref.train_coref_ranker --input ontogum/conll --input wikicoref \\
        --input coref_data.jsonl --output models/coref.pt
"""

import argparse
import bisect
import difflib
import json
import logging
import os
import random
import tempfile
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import torch

from lang3s.core import config
from lang3s.core.schema import File
from lang3s.nlp.pipeline.coref.neural_examples import batch_anaphor_examples, iter_anaphor_examples, run_sieve_stage
from lang3s.nlp.pipeline.coref.ranker import MASK_SCORE, FastCorefRanker
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention, extract_sieve_mentions
from lang3s.nlp.pipeline.coref.sieve_state import CorefState
from lang3s.nlp.schema import Document, Metadata, TextAnnotation
from lang3s.training.coref.coref_corpora import CorefDocument, read_corpus
from lang3s.training.coref.feature_cache import (
    GOLD_KINDS,
    CachedDocument,
    FeatureCache,
    TrainingExample,
    cache_key,
    feature_fingerprint,
)
from lang3s.training.coref.link_metrics import LinkRecord, choose_threshold, link_metrics

if TYPE_CHECKING:
    from lang3s.nlp.pipeline.typedefs import Pipeline

__all__ = [
    "EXAMPLE_FORMAT",
    "GoldAlignment",
    "TrainingExample",
    "align_gold_mentions",
    "build_document",
    "count_masked",
    "discover_inputs",
    "document_loss",
    "evaluate",
    "is_masked",
    "link_records",
    "main",
    "mention_losses",
    "split_documents",
    "train_ranker",
]

logger = logging.getLogger(__name__)

CORPUS_SUFFIXES = (".v4_gold_conll", ".conll", ".jsonl")
MAX_ANTECEDENTS = 50
MAX_DISTANCE_BINS = 10
HIDDEN_DIM = 1024
META_DIM = 16
FEATURE_VERSION = 2
LEARNING_RATE = 1e-4
MAX_GRAD_NORM = 5.0
PIPELINE_BATCH_SIZE = 8
EXAMPLE_FORMAT = "hybrid-v1"
"""Checkpoint ``example_format``: trained on the hybrid neural pass's examples (``iter_anaphor_examples``)."""


# --------------------------------------------------------------------------------------------------------------------
# Inputs and splits
# --------------------------------------------------------------------------------------------------------------------


def _is_corpus_file(path: Path) -> bool:
    return path.is_file() and path.name.lower().endswith(CORPUS_SUFFIXES)


def discover_inputs(paths: Sequence[Path]) -> list[Path]:
    """Expand ``paths`` in order: files are kept, directories give their corpus files sorted by name."""
    found: list[Path] = []
    for path in paths:
        if path.is_dir():
            found.extend(sorted((p for p in path.iterdir() if _is_corpus_file(p)), key=lambda p: p.name))
        else:
            found.append(path)
    return found


def split_documents(
    documents: Sequence[CorefDocument], dev_fraction: float, seed: int
) -> tuple[list[CorefDocument], list[CorefDocument]]:
    """Split whole documents into ``(train, dev)`` with the seed, keeping one document on each side when possible."""
    n = len(documents)
    if n < 2:
        return list(documents), []
    n_dev = min(max(round(n * dev_fraction), 1), n - 1)
    order = list(range(n))
    random.Random(seed).shuffle(order)
    dev_ids = set(order[:n_dev])
    train = [doc for i, doc in enumerate(documents) if i not in dev_ids]
    dev = [doc for i, doc in enumerate(documents) if i in dev_ids]
    return train, dev


# --------------------------------------------------------------------------------------------------------------------
# Gold mention alignment
# --------------------------------------------------------------------------------------------------------------------


def _offset_map(source: str, target: str) -> Callable[[int], int]:
    """Map character offsets in ``source`` onto ``target`` (the pipeline may normalize the text)."""
    if len(source) == len(target):
        return lambda i: i
    mapping = [0] * (len(source) + 1)
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, source, target, autojunk=False).get_opcodes():
        for k in range(i1, i2):
            mapping[k] = j1 + (k - i1) if tag == "equal" else min(j1 + (k - i1), j2)
    mapping[len(source)] = len(target)
    return lambda i: mapping[i]


def _span_head(tokens: Sequence[TextAnnotation]) -> TextAnnotation:
    """Syntactic head of a token run, with the same rule as ``TextAnnotation.head``."""
    positions = {token.start for token in tokens}
    for token in tokens:
        head = token.get(Metadata.HEAD, None)
        if head is not None and (head not in positions or head == token.start):
            return token
    return tokens[-1]


@dataclass(frozen=True)
class GoldAlignment:
    """Gold mentions aligned to sieve mentions.

    Attributes:
        clusters: Sieve mention index to the gold cluster index of the gold mention aligned to it.
        counts: Each of ``GOLD_KINDS`` to ``{"aligned": n, "dropped": n}``.
    """

    clusters: dict[int, int]
    counts: dict[str, dict[str, int]]


def _mention_kind(mention: SieveMention) -> str:
    """``entity`` for an entity mention (even a pronoun one), else ``pronoun`` or ``nominal``."""
    if mention.is_entity:
        return "entity"
    return "pronoun" if mention.is_pronoun else "nominal"


def align_gold_mentions(
    coref_doc: CorefDocument, document: Document, mentions: Sequence[SieveMention]
) -> GoldAlignment:
    """Align gold mentions to the sieve ``mentions`` of ``document`` by head token.

    Gold mentions are visited in ``(start, -end)`` order. Each takes the first unused mention with its head token,
    preferring one with exactly its span, and each mention is used at most once. An aligned gold mention is counted
    under its mention's kind (``entity``, then ``pronoun``, else ``nominal``); a dropped one is ``entity`` when its head
    token lies inside a document entity, else ``pronoun`` when its head token is a ``PRON``, else ``nominal``.
    """
    gold = sorted(
        ((start, end, cluster) for cluster, spans in enumerate(coref_doc.clusters) for start, end in spans),
        key=lambda m: (m[0], -m[1], m[2]),
    )
    tokens = [t for t in document.text.tokens if t.get(Metadata.START_CHAR, None) is not None]
    tok_starts = [int(t.get(Metadata.START_CHAR)) for t in tokens]  # type: ignore[arg-type]
    tok_ends = [int(t.get(Metadata.END_CHAR, s)) for t, s in zip(tokens, tok_starts)]  # type: ignore[arg-type]

    by_head: dict[int, list[SieveMention]] = defaultdict(list)
    for mention in mentions:
        if mention.head is not None:
            by_head[mention.head.start].append(mention)
    entity_tokens = {i for entity in document.text.entities for i in range(entity.start, entity.end)}

    to_target = _offset_map(coref_doc.text, document.text.content)
    clusters: dict[int, int] = {}
    counts = {kind: {"aligned": 0, "dropped": 0} for kind in GOLD_KINDS}
    for start, end, cluster in gold:
        char_start, char_end = to_target(start), to_target(end)
        first = bisect.bisect_right(tok_ends, char_start)
        run = [t for t, s in zip(tokens[first:], tok_starts[first:]) if s < char_end]
        if not run:
            counts["nominal"]["dropped"] += 1
            continue
        head = _span_head(run)
        candidates = [m for m in by_head.get(head.start, []) if m.index not in clusters]
        if not candidates:
            kind = "entity" if head.start in entity_tokens else "pronoun" if head.value == "PRON" else "nominal"
            counts[kind]["dropped"] += 1
            continue
        exact = [m for m in candidates if m.start == run[0].start and m.end == run[-1].end]
        mention = (exact or candidates)[0]
        clusters[mention.index] = cluster
        counts[_mention_kind(mention)]["aligned"] += 1
    return GoldAlignment(clusters=clusters, counts=counts)


# --------------------------------------------------------------------------------------------------------------------
# Training examples
# --------------------------------------------------------------------------------------------------------------------


def _annotate(pipeline: "Pipeline", documents: Sequence[CorefDocument]) -> list[Document]:
    files = [File(content=doc.text, doc_id=doc.doc_id, metadata={"language": "en"}) for doc in documents]
    annotated = [doc for batch in pipeline(files, batch_size=PIPELINE_BATCH_SIZE) for doc in batch]
    if len(annotated) != len(documents):
        raise RuntimeError(f"the pipeline returned {len(annotated)} documents for {len(documents)} inputs")
    return annotated


def _training_example(state: CorefState, alignment: GoldAlignment, source: str) -> TrainingExample | None:
    """The shared builder's examples for ``state`` with their gold targets, or ``None`` when there are none.

    Each anaphor is trained toward the candidate clusters that hold a mention aligned to its gold cluster, else toward
    the dummy (position 0).
    """
    examples = list(iter_anaphor_examples(state, max_antecedents=MAX_ANTECEDENTS, max_distance_bins=MAX_DISTANCE_BINS))
    if not examples:
        return None
    pairs = batch_anaphor_examples(examples)
    targets: list[tuple[torch.Tensor, torch.Tensor, set[int]]] = []
    for k, example in enumerate(examples):
        cluster = alignment.clusters.get(example.anaphor.index)
        gold = [
            position + 1
            for position, root in enumerate(example.roots)
            if cluster is not None
            and any(alignment.clusters.get(m.index) == cluster for m in state.cluster_of(root).mentions)
        ] or [0]
        targets.append((torch.tensor(pairs.routing[k]), torch.tensor(gold), set(gold)))
    return TrainingExample(
        source=source,
        pairs=pairs,
        targets=targets,
        gender_idx=[int(example.anaphor_features["gender_idx"]) for example in examples],
        embedding_dim=int(examples[0].anaphor_features["emb"].shape[-1]),
        kinds=["entity" if example.anaphor.is_entity else "nominal" for example in examples],
    )


def build_document(coref_doc: CorefDocument, document: Document) -> CachedDocument:
    """One annotated document's post-sieve and pre-sieve examples (each ``None`` without anaphors) and gold counts.

    The post-sieve example comes from a state on which the sieve stage ran (what the neural pass scores), the pre-sieve
    example from a state over the same sieve mentions in which every mention is its own cluster. Both go through the
    shared builder and get their gold targets the same way.
    """
    mentions = extract_sieve_mentions(document)
    alignment = align_gold_mentions(coref_doc, document, mentions)
    post_sieve = CorefState(mentions, language_code=document.language)
    run_sieve_stage(post_sieve, document)
    pre_sieve = CorefState(mentions, language_code=document.language)
    return CachedDocument(
        example=_training_example(post_sieve, alignment, coref_doc.source),
        pre_sieve_example=_training_example(pre_sieve, alignment, coref_doc.source),
        gold_total=sum(len(c) for c in coref_doc.clusters),
        dropped=sum(counts["dropped"] for counts in alignment.counts.values()),
        gold_counts=alignment.counts,
    )


def _build_examples(pipeline: "Pipeline", documents: Sequence[CorefDocument]) -> list[CachedDocument]:
    """Run the documents through the pipeline and build each one's example and mention counts, in order."""
    if not documents:
        return []
    return [build_document(coref_doc, doc) for coref_doc, doc in zip(documents, _annotate(pipeline, documents))]


def _document_features(
    documents: Sequence[CorefDocument], get_pipeline: Callable[[], "Pipeline"], cache: FeatureCache | None
) -> list[CachedDocument]:
    """Each document's features in order: from the cache when possible, else from the pipeline (then cached).

    The pipeline is requested only when some document misses the cache.
    """
    if cache is None:
        return _build_examples(get_pipeline(), documents)
    fingerprint = feature_fingerprint()
    keys = [cache_key(doc, fingerprint) for doc in documents]
    results: list[CachedDocument | None] = [cache.load(key) for key in keys]
    misses = [i for i, result in enumerate(results) if result is None]
    logger.info("Feature cache %s: %d hits, %d misses", cache.directory, len(documents) - len(misses), len(misses))
    if misses:
        built = _build_examples(get_pipeline(), [documents[i] for i in misses])
        for i, entry in zip(misses, built):
            results[i] = entry
            try:
                cache.store(keys[i], entry)
            except (OSError, RuntimeError) as exc:
                logger.warning("Could not write the feature cache entry for %s: %s", documents[i].doc_id, exc)
    return [result for result in results if result is not None]


def _examples(entries: Sequence[CachedDocument]) -> list[TrainingExample]:
    return [entry.example for entry in entries if entry.example is not None]


def _pre_sieve_examples(entries: Sequence[CachedDocument]) -> list[TrainingExample]:
    return [entry.pre_sieve_example for entry in entries if entry.pre_sieve_example is not None]


def _anaphor_counts(examples: Sequence[TrainingExample]) -> dict[str, int]:
    """The examples' anaphors and how many of them have a gold antecedent (a gold set other than ``{0}``)."""
    return {
        "anaphors": sum(len(example.targets) for example in examples),
        "with_gold_antecedent": sum(gold_set != {0} for example in examples for _, _, gold_set in example.targets),
    }


def _mention_scores(
    model: FastCorefRanker, example: TrainingExample
) -> Iterator[tuple[torch.Tensor, torch.Tensor, set[int]]]:
    """Yield, per mention, its scores with its own no-antecedent score first, the gold positions, and the gold set.

    The no-antecedent score is the ``no_antecedent_scores`` row of the anaphor's first pair.
    """
    pairs = example.pairs
    scores = model.batch_predict(pairs.mention_batch, pairs.candidate_batch, pairs.distances)
    no_antecedent = model.no_antecedent_scores(pairs.mention_batch)
    for indices, gold, gold_set in example.targets:
        yield torch.cat([no_antecedent[indices[0]].view(1), scores[indices]]), gold, gold_set


def is_masked(all_scores: torch.Tensor, gold_set: set[int]) -> bool:
    """Whether no model can rank a gold antecedent: no antecedent is not gold and every gold score is hard-masked.

    ``all_scores`` has the no-antecedent score at position 0, and ``gold_set`` holds the gold score positions.
    """
    if 0 in gold_set:
        return False
    return all(float(all_scores[position]) <= MASK_SCORE for position in gold_set)


def mention_losses(
    model: FastCorefRanker, example: TrainingExample, no_antecedent_weight: float = 1.0
) -> tuple[list[torch.Tensor], int]:
    """Per-mention losses (-log of the summed gold probability) of the unmasked mentions, and the masked count.

    The loss of a mention whose only gold answer is no antecedent (gold set ``{0}``) is multiplied by
    ``no_antecedent_weight``.
    """
    losses: list[torch.Tensor] = []
    masked = 0
    for all_scores, gold, gold_set in _mention_scores(model, example):
        if is_masked(all_scores, gold_set):
            masked += 1
            continue
        loss = -torch.logsumexp(torch.log_softmax(all_scores, dim=0)[gold], dim=0)
        losses.append(loss * no_antecedent_weight if gold_set == {0} else loss)
    return losses, masked


def document_loss(
    model: FastCorefRanker, example: TrainingExample, no_antecedent_weight: float = 1.0
) -> torch.Tensor | None:
    """Mean weighted loss over the document's unmasked mentions, or ``None`` when every mention is masked."""
    losses, _ = mention_losses(model, example, no_antecedent_weight=no_antecedent_weight)
    return torch.stack(losses).mean() if losses else None


def train_ranker(
    model: FastCorefRanker,
    examples: Sequence[TrainingExample],
    epochs: int,
    rng: random.Random,
    on_epoch: Callable[[int], None] | None = None,
    no_antecedent_weight: float = 1.0,
) -> list[float]:
    """Train with one Adam step per document that has an unmasked mention; return each epoch's mean mention loss.

    The epoch loss is averaged over unmasked mentions (0.0 when there are none); masked mentions add no loss, and the
    loss of a mention whose gold answer is no antecedent is multiplied by ``no_antecedent_weight``. ``on_epoch`` is
    called with the 1-based epoch number after each epoch.
    """
    optimizer = torch.optim.Adam([p for p in model.parameters() if p.requires_grad], lr=LEARNING_RATE)
    order = list(range(len(examples)))
    epoch_losses: list[float] = []
    for epoch in range(1, epochs + 1):
        model.train()
        rng.shuffle(order)
        total = 0.0
        count = 0
        for idx in order:
            optimizer.zero_grad()
            losses, _ = mention_losses(model, examples[idx], no_antecedent_weight=no_antecedent_weight)
            if not losses:
                continue
            stacked = torch.stack(losses)
            loss = stacked.mean()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), MAX_GRAD_NORM)
            optimizer.step()
            total += float(stacked.detach().sum().item())
            count += len(losses)
        mean = total / count if count else 0.0
        epoch_losses.append(mean)
        logger.info("Epoch %d/%d: mean train loss %.4f over %d unmasked mentions", epoch, epochs, mean, count)
        if on_epoch is not None:
            on_epoch(epoch)
    return epoch_losses


def count_masked(model: FastCorefRanker, examples: Sequence[TrainingExample]) -> int:
    """Number of mentions whose gold antecedents are all hard-masked."""
    model.eval()
    masked = 0
    with torch.inference_mode():
        for example in examples:
            for all_scores, _, gold_set in _mention_scores(model, example):
                masked += is_masked(all_scores, gold_set)
    return masked


def link_records(model: FastCorefRanker, examples: Sequence[TrainingExample]) -> list[LinkRecord]:
    """One ``LinkRecord`` per anaphor, in order: its best candidate's margin over its own no-antecedent score.

    The best candidate is the argmax over the candidates (position 0, no antecedent, excluded).
    """
    records: list[LinkRecord] = []
    model.eval()
    with torch.inference_mode():
        for example in examples:
            for (all_scores, _, gold_set), kind in zip(_mention_scores(model, example), example.kinds):
                best = int(torch.argmax(all_scores[1:]).item()) + 1
                records.append(
                    LinkRecord(
                        margin=float(all_scores[best] - all_scores[0]),
                        best_is_gold=best in gold_set,
                        has_gold_candidate=gold_set != {0},
                        kind=kind,
                    )
                )
    return records


def _accuracy(counts: dict[str, list[int]]) -> dict[str, float]:
    return {key: correct / seen for key, (correct, seen) in sorted(counts.items()) if seen}


def evaluate(model: FastCorefRanker, examples: Sequence[TrainingExample]) -> dict[str, Any]:
    """Dev antecedent accuracy over anaphors: overall, per source, per gender_idx and per anaphor kind."""
    correct = seen = 0
    by_source: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    by_gender: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    by_kind: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    model.eval()
    with torch.inference_mode():
        for example in examples:
            scored = zip(_mention_scores(model, example), example.gender_idx, example.kinds)
            for (all_scores, _, gold_set), gender, kind in scored:
                hit = int(int(torch.argmax(all_scores).item()) in gold_set)
                correct += hit
                seen += 1
                for counts in (by_source[example.source], by_gender[str(gender)], by_kind[kind]):
                    counts[0] += hit
                    counts[1] += 1
    return {
        "dev_accuracy": correct / seen if seen else 0.0,
        "dev_accuracy_by_source": _accuracy(by_source),
        "dev_accuracy_by_gender_idx": _accuracy(by_gender),
        "dev_accuracy_by_kind": _accuracy(by_kind),
    }


def _gold_mentions(entries: Sequence[CachedDocument]) -> dict[str, dict[str, int]]:
    """The documents' aligned and dropped gold mentions per kind, summed."""
    totals = {kind: {"aligned": 0, "dropped": 0} for kind in GOLD_KINDS}
    for entry in entries:
        for kind, counts in entry.gold_counts.items():
            for key, n in counts.items():
                totals[kind][key] += n
    return totals


# --------------------------------------------------------------------------------------------------------------------
# Outputs
# --------------------------------------------------------------------------------------------------------------------


def _temp_path(target: Path) -> Path:
    fd, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    os.close(fd)
    return Path(name)


def _write_outputs(output: Path, checkpoint: dict[str, Any], metrics: dict[str, Any]) -> Path:
    """Write the checkpoint and metrics to temp files in the output directory, then move them into place."""
    output.parent.mkdir(parents=True, exist_ok=True)
    metrics_path = Path(f"{output}.metrics.json")
    temps: list[Path] = []
    try:
        temps.append(tmp_checkpoint := _temp_path(output))
        temps.append(tmp_metrics := _temp_path(metrics_path))
        torch.save(checkpoint, tmp_checkpoint)
        tmp_metrics.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_checkpoint, output)
        os.replace(tmp_metrics, metrics_path)
    finally:
        for temp in temps:
            temp.unlink(missing_ok=True)
    return metrics_path


@contextmanager
def _seeded(seed: int) -> Iterator[None]:
    """Seed ``random``, numpy and torch, and use deterministic torch algorithms for the duration."""
    previous = torch.are_deterministic_algorithms_enabled()
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.use_deterministic_algorithms(True)
    try:
        yield
    finally:
        torch.use_deterministic_algorithms(previous)


# --------------------------------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------------------------------


def _fraction(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a number, got {text!r}") from None
    if not 0.0 < value < 1.0:
        raise argparse.ArgumentTypeError(f"must be between 0 and 1 (exclusive), got {value}")
    return value


def _precision(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a number, got {text!r}") from None
    if not 0.0 < value <= 1.0:
        raise argparse.ArgumentTypeError(f"must be above 0 and at most 1, got {value}")
    return value


def _positive_float(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a number, got {text!r}") from None
    if not value > 0.0:
        raise argparse.ArgumentTypeError(f"must be above 0, got {value}")
    return value


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected an integer, got {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--input",
        type=Path,
        action="append",
        required=True,
        help="Corpus file (.conll, .v4_gold_conll, .jsonl) or directory of them (repeatable).",
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="Checkpoint path, e.g. models/coref.pt; metrics go next to it."
    )
    parser.add_argument("--epochs", type=_positive_int, default=10, help="Training epochs (default: 10).")
    parser.add_argument("--seed", type=int, default=13, help="Seed for the split, shuffling and torch (default: 13).")
    parser.add_argument(
        "--dev-fraction", type=_fraction, default=0.1, help="Fraction of documents held out for dev (default: 0.1)."
    )
    parser.add_argument(
        "--target-precision",
        type=_precision,
        default=0.8,
        help="Dev link precision the merge threshold must reach, in (0, 1] (default: 0.8).",
    )
    parser.add_argument(
        "--no-antecedent-weight",
        type=_positive_float,
        default=1.0,
        help="Weight of the training loss of anaphors whose gold answer is no antecedent, above 0 (default: 1.0).",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=None,
        help="Directory of cached per-document features (default: <root_dir>/cache/coref_features).",
    )
    parser.add_argument(
        "--no-cache", action="store_true", help="Neither read nor write the feature cache; run every document."
    )
    return parser


class _EpochSelection:
    """Per-epoch callback for ``train_ranker`` that keeps the epoch with the best dev link F1.

    Each epoch's threshold is the lowest margin whose dev link precision reaches ``target_precision``; its link F1 is
    ``None`` without one. Ties keep the earliest epoch; when no epoch has a threshold, the last epoch is kept.
    """

    def __init__(
        self, model: FastCorefRanker, dev_examples: Sequence[TrainingExample], target_precision: float
    ) -> None:
        self.model = model
        self.dev_examples = dev_examples
        self.target_precision = target_precision
        self.epochs: list[dict[str, Any]] = []
        self.saved_epoch = 0
        self.saved_records: list[LinkRecord] = []
        self._best: tuple[float, float, dict[str, torch.Tensor]] | None = None

    def __call__(self, epoch: int) -> None:
        records = link_records(self.model, self.dev_examples)
        threshold = choose_threshold(records, self.target_precision)
        f1 = None if threshold is None else float(link_metrics(records, threshold)["link_f1"])
        self.epochs.append({"epoch": epoch, "threshold": threshold, "link_f1": f1})
        logger.info("Epoch %d: dev merge threshold %s, link F1 %s", epoch, threshold, f1)
        if threshold is not None and f1 is not None and (self._best is None or f1 > self._best[0]):
            state = {k: v.detach().cpu().clone() for k, v in self.model.state_dict().items()}
            self._best = (f1, threshold, state)
            self.saved_epoch, self.saved_records = epoch, records
        elif self._best is None:
            self.saved_epoch, self.saved_records = epoch, records

    def restore(self) -> float | None:
        """Load the saved epoch's weights into the model and return its merge threshold (``None`` without one)."""
        if self._best is None:
            return None
        _, threshold, state = self._best
        self.model.load_state_dict(state)
        return threshold


def _default_pipeline() -> "Pipeline":
    """Tokenization, embedding, heavy tagger and NER, the steps before coref at inference.

    Imported here so models load only after the arguments are validated.
    """
    from lang3s.nlp.pipeline.core import build_pipeline, pre_coref_steps

    return build_pipeline(steps=pre_coref_steps())


def main(argv: Sequence[str] | None = None, *, pipeline: "Pipeline | None" = None) -> int:
    """Train the ranker; ``pipeline`` replaces the default annotation pipeline (for tests)."""
    parser = _parser()
    args = parser.parse_args(argv)
    for path in args.input:
        if not path.exists():
            parser.error(f"input not found: {path}")
    inputs = discover_inputs(args.input)
    if not inputs:
        parser.error("no corpus files (.conll, .v4_gold_conll, .jsonl) found in the inputs")

    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    documents = [doc for path in inputs for doc in read_corpus(path)]
    train_docs, dev_docs = split_documents(documents, args.dev_fraction, args.seed)
    logger.info("Read %d documents: %d train, %d dev", len(documents), len(train_docs), len(dev_docs))

    def get_pipeline() -> "Pipeline":
        return pipeline if pipeline is not None else _default_pipeline()

    cache = None if args.no_cache else FeatureCache(args.cache_dir or config.root_dir / "cache" / "coref_features")
    with _seeded(args.seed):
        entries = _document_features([*train_docs, *dev_docs], get_pipeline, cache)
        post_sieve_train = _examples(entries[: len(train_docs)])
        pre_sieve_train = _pre_sieve_examples(entries[: len(train_docs)])
        train_examples = [*post_sieve_train, *pre_sieve_train]
        dev_examples = _examples(entries[len(train_docs) :])
        if not dev_examples:
            logger.warning(
                "The dev split has no dev examples: the merge threshold cannot be calibrated and the checkpoint's "
                "merge_threshold will be null"
            )
        gold_mentions = _gold_mentions(entries)
        logger.info(
            "Dropped %d of %d gold mentions that align with no sieve mention",
            sum(entry.dropped for entry in entries),
            sum(entry.gold_total for entry in entries),
        )
        logger.info("Gold mentions per kind: %s", json.dumps(gold_mentions, sort_keys=True))
        if not train_examples:
            logger.error("No training document has an anaphor with candidates; nothing to train on")
            return 1

        # Reseed so the model starts the same whether the features came from the cache or the pipeline.
        random.seed(args.seed)
        np.random.seed(args.seed)
        torch.manual_seed(args.seed)
        embedding_dim = train_examples[0].embedding_dim
        model = FastCorefRanker(
            embedding_dim=embedding_dim,
            hidden_dim=HIDDEN_DIM,
            meta_dim=META_DIM,
            max_distance_bins=MAX_DISTANCE_BINS,
            device="cpu",
            feature_version=FEATURE_VERSION,
        )
        selection = _EpochSelection(model, dev_examples, args.target_precision)
        train_ranker(
            model,
            train_examples,
            args.epochs,
            random.Random(args.seed),
            on_epoch=selection,
            no_antecedent_weight=args.no_antecedent_weight,
        )
        merge_threshold = selection.restore()
        metrics = evaluate(model, dev_examples)
        masked_train = count_masked(model, train_examples)
        masked_dev = count_masked(model, dev_examples)
        logger.info("Masked mentions (every gold antecedent hard-masked): %d train, %d dev", masked_train, masked_dev)
        metrics |= {
            "masked_train_mentions": masked_train,
            "masked_dev_mentions": masked_dev,
            "gold_mentions": gold_mentions,
            "training_anaphors": {
                "pre_sieve": _anaphor_counts(pre_sieve_train),
                "post_sieve": _anaphor_counts(post_sieve_train),
            },
            "no_antecedent_weight": args.no_antecedent_weight,
            "link_metrics": link_metrics(selection.saved_records, 0.0 if merge_threshold is None else merge_threshold),
            "epochs": selection.epochs,
            "saved_epoch": selection.saved_epoch,
            "merge_threshold": merge_threshold,
            "target_precision": args.target_precision,
        }

    checkpoint = {
        "embedding_dim": embedding_dim,
        "hidden_dim": HIDDEN_DIM,
        "max_distance_bins": MAX_DISTANCE_BINS,
        "model_state_dict": {k: v.detach().cpu().clone() for k, v in model.state_dict().items()},
        "example_format": EXAMPLE_FORMAT,
        "feature_version": FEATURE_VERSION,
        "meta_dim": META_DIM,
        "merge_threshold": merge_threshold,
    }
    report = {"seed": args.seed, "inputs": [str(p) for p in inputs], **metrics}
    metrics_path = _write_outputs(args.output, checkpoint, report)
    logger.info("Dev antecedent accuracy %.4f; wrote %s and %s", metrics["dev_accuracy"], args.output, metrics_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
