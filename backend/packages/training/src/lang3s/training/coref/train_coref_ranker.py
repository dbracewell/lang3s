"""Train the in-document coreference ranker (``FastCorefRanker``) from coreference corpora.

Reads OntoGUM ``.conll``, WikiCoref ``.v4_gold_conll`` and inline-tagged JSONL corpora (see ``coref_corpora``), splits
them by document with ``--seed``, and runs every document through the same ``lang3s.nlp`` pipeline as inference (spaCy
tokenization, embedding, NER). Gold mentions are aligned to the ranker-eligible NER entities by head token, and
features and candidate pairs come from the inference ``create_coref_mention`` and ``build_candidate_pairs``, so
training and inference features cannot drift. The checkpoint is written atomically with the keys
``InDocumentCoref.load_coref_model`` reads, next to ``<output>.metrics.json`` with the dev antecedent accuracy.
Each document's features are cached under ``--cache-dir`` (see ``feature_cache``) unless ``--no-cache`` is given::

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
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import torch

from lang3s.core import config
from lang3s.core.schema import File
from lang3s.nlp.pipeline.coref import (
    MASK_SCORE,
    FastCorefRanker,
    build_candidate_pairs,
    candidate_start,
    create_coref_mention,
    is_ranker_mention,
)
from lang3s.nlp.schema import Document, Metadata, TextAnnotation
from lang3s.training.coref.coref_corpora import CorefDocument, read_corpus
from lang3s.training.coref.feature_cache import (
    CachedDocument,
    FeatureCache,
    TrainingExample,
    cache_key,
    feature_fingerprint,
)

if TYPE_CHECKING:
    from lang3s.nlp.pipeline.typedefs import Pipeline

__all__ = [
    "TrainingExample",
    "align_gold_mentions",
    "count_masked",
    "discover_inputs",
    "document_loss",
    "evaluate",
    "is_masked",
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
LEARNING_RATE = 1e-4
MAX_GRAD_NORM = 5.0
PIPELINE_BATCH_SIZE = 8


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


def align_gold_mentions(coref_doc: CorefDocument, document: Document) -> tuple[list[tuple[TextAnnotation, int]], int]:
    """Align gold mentions to the ranker-eligible entities of ``document`` by head token.

    Each entity is used at most once; a gold mention whose head matches no unused eligible entity is dropped.

    Returns:
        ``(entity, cluster index)`` pairs sorted by ``(start, -end)``, and the number of dropped gold mentions.
    """
    gold = sorted(
        ((start, end, cluster) for cluster, spans in enumerate(coref_doc.clusters) for start, end in spans),
        key=lambda m: (m[0], -m[1], m[2]),
    )
    tokens = [t for t in document.text.tokens if t.get(Metadata.START_CHAR, None) is not None]
    tok_starts = [int(t.get(Metadata.START_CHAR)) for t in tokens]  # type: ignore[arg-type]
    tok_ends = [int(t.get(Metadata.END_CHAR, s)) for t, s in zip(tokens, tok_starts)]  # type: ignore[arg-type]

    entities = sorted(
        (e for e in document.text.entities if is_ranker_mention(e, document.language)),
        key=lambda e: (e.start, -e.end),
    )
    by_head: dict[int, list[TextAnnotation]] = defaultdict(list)
    for entity in entities:
        by_head[entity.head.start].append(entity)

    to_target = _offset_map(coref_doc.text, document.text.content)
    used: set[str] = set()
    aligned: list[tuple[TextAnnotation, int]] = []
    for start, end, cluster in gold:
        char_start, char_end = to_target(start), to_target(end)
        first = bisect.bisect_right(tok_ends, char_start)
        run = [t for t, s in zip(tokens[first:], tok_starts[first:]) if s < char_end]
        if not run:
            continue
        candidates = [e for e in by_head.get(_span_head(run).start, []) if e.id not in used]
        if not candidates:
            continue
        exact = [e for e in candidates if e.start == run[0].start and e.end == run[-1].end]
        entity = (exact or candidates)[0]
        used.add(entity.id)
        aligned.append((entity, cluster))

    aligned.sort(key=lambda pair: (pair[0].start, -pair[0].end))
    return aligned, len(gold) - len(aligned)


# --------------------------------------------------------------------------------------------------------------------
# Training examples
# --------------------------------------------------------------------------------------------------------------------


def _annotate(pipeline: "Pipeline", documents: Sequence[CorefDocument]) -> list[Document]:
    files = [File(content=doc.text, doc_id=doc.doc_id, metadata={"language": "en"}) for doc in documents]
    annotated = [doc for batch in pipeline(files, batch_size=PIPELINE_BATCH_SIZE) for doc in batch]
    if len(annotated) != len(documents):
        raise RuntimeError(f"the pipeline returned {len(annotated)} documents for {len(documents)} inputs")
    return annotated


def _build_document(coref_doc: CorefDocument, document: Document) -> CachedDocument:
    """One document's example (``None`` without candidate pairs) and its gold and dropped mention counts."""
    aligned, dropped = align_gold_mentions(coref_doc, document)
    total = sum(len(c) for c in coref_doc.clusters)
    mentions = [entity for entity, _ in aligned]
    clusters = [cluster for _, cluster in aligned]
    features = [create_coref_mention(mention) for mention in mentions]
    pairs = build_candidate_pairs(
        mentions, features, max_antecedents=MAX_ANTECEDENTS, max_distance_bins=MAX_DISTANCE_BINS
    )
    if pairs is None:
        return CachedDocument(example=None, gold_total=total, dropped=dropped)
    targets: list[tuple[torch.Tensor, torch.Tensor, set[int]]] = []
    genders: list[int] = []
    for i, indices in pairs.routing.items():
        start = candidate_start(mentions[i], i, MAX_ANTECEDENTS)
        gold = [1 + (j - start) for j in range(start, i) if clusters[j] == clusters[i]] or [0]
        targets.append((torch.tensor(indices), torch.tensor(gold), set(gold)))
        genders.append(int(features[i]["gender_idx"]))
    example = TrainingExample(
        source=coref_doc.source,
        pairs=pairs,
        targets=targets,
        gender_idx=genders,
        embedding_dim=int(features[0]["emb"].shape[-1]),
    )
    return CachedDocument(example=example, gold_total=total, dropped=dropped)


def _build_examples(pipeline: "Pipeline", documents: Sequence[CorefDocument]) -> list[CachedDocument]:
    """Run the documents through the pipeline and build each one's example and mention counts, in order."""
    if not documents:
        return []
    return [_build_document(coref_doc, doc) for coref_doc, doc in zip(documents, _annotate(pipeline, documents))]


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


def _mention_scores(
    model: FastCorefRanker, example: TrainingExample
) -> Iterator[tuple[torch.Tensor, torch.Tensor, set[int]]]:
    """Yield, per mention, its scores with the dummy score first, the gold positions, and the gold set."""
    pairs = example.pairs
    scores = model.batch_predict(pairs.mention_batch, pairs.candidate_batch, pairs.distances)
    dummy = model.dummy_score.view(1)
    for indices, gold, gold_set in example.targets:
        yield torch.cat([dummy, scores[indices]]), gold, gold_set


def is_masked(all_scores: torch.Tensor, gold_set: set[int]) -> bool:
    """Whether no model can rank a gold antecedent: the dummy is not gold and every gold score is hard-masked.

    ``all_scores`` has the dummy score at position 0, and ``gold_set`` holds the gold score positions.
    """
    if 0 in gold_set:
        return False
    return all(float(all_scores[position]) <= MASK_SCORE for position in gold_set)


def mention_losses(model: FastCorefRanker, example: TrainingExample) -> tuple[list[torch.Tensor], int]:
    """Per-mention losses (-log of the summed gold probability) of the unmasked mentions, and the masked count."""
    losses: list[torch.Tensor] = []
    masked = 0
    for all_scores, gold, gold_set in _mention_scores(model, example):
        if is_masked(all_scores, gold_set):
            masked += 1
            continue
        losses.append(-torch.logsumexp(torch.log_softmax(all_scores, dim=0)[gold], dim=0))
    return losses, masked


def document_loss(model: FastCorefRanker, example: TrainingExample) -> torch.Tensor | None:
    """Mean loss over the document's unmasked mentions, or ``None`` when every mention is masked."""
    losses, _ = mention_losses(model, example)
    return torch.stack(losses).mean() if losses else None


def train_ranker(
    model: FastCorefRanker, examples: Sequence[TrainingExample], epochs: int, rng: random.Random
) -> list[float]:
    """Train with one Adam step per document that has an unmasked mention; return each epoch's mean mention loss.

    The epoch loss is averaged over unmasked mentions (0.0 when there are none); masked mentions add no loss.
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
            losses, _ = mention_losses(model, examples[idx])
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


def _accuracy(counts: dict[str, list[int]]) -> dict[str, float]:
    return {key: correct / seen for key, (correct, seen) in sorted(counts.items()) if seen}


def evaluate(model: FastCorefRanker, examples: Sequence[TrainingExample]) -> dict[str, Any]:
    """Dev antecedent accuracy over mentions with at least one candidate: overall, per source and per gender_idx."""
    correct = seen = 0
    by_source: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    by_gender: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    model.eval()
    with torch.inference_mode():
        for example in examples:
            for (all_scores, _, gold_set), gender in zip(_mention_scores(model, example), example.gender_idx):
                hit = int(int(torch.argmax(all_scores).item()) in gold_set)
                correct += hit
                seen += 1
                for counts in (by_source[example.source], by_gender[str(gender)]):
                    counts[0] += hit
                    counts[1] += 1
    return {
        "dev_accuracy": correct / seen if seen else 0.0,
        "dev_accuracy_by_source": _accuracy(by_source),
        "dev_accuracy_by_gender_idx": _accuracy(by_gender),
    }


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
        "--cache-dir",
        type=Path,
        default=None,
        help="Directory of cached per-document features (default: <root_dir>/cache/coref_features).",
    )
    parser.add_argument(
        "--no-cache", action="store_true", help="Neither read nor write the feature cache; run every document."
    )
    return parser


def _default_pipeline() -> "Pipeline":
    """Tokenization, embedding and NER, as at inference; imported here so models load only after validation."""
    from lang3s.nlp.pipeline.core import build_pipeline
    from lang3s.nlp.pipeline.ner import ner_pipeline_step

    return build_pipeline(steps=[ner_pipeline_step])


def main(argv: Sequence[str] | None = None, *, pipeline: "Pipeline | None" = None) -> int:
    """Train the ranker; ``pipeline`` replaces the default tokenization, embedding and NER pipeline (for tests)."""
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
        train_examples = _examples(entries[: len(train_docs)])
        dev_examples = _examples(entries[len(train_docs) :])
        logger.info(
            "Dropped %d of %d gold mentions that align with no ranker mention",
            sum(entry.dropped for entry in entries),
            sum(entry.gold_total for entry in entries),
        )
        if not train_examples:
            logger.error("No training document has two aligned mentions; nothing to train on")
            return 1

        # Reseed so the model starts the same whether the features came from the cache or the pipeline.
        random.seed(args.seed)
        np.random.seed(args.seed)
        torch.manual_seed(args.seed)
        embedding_dim = train_examples[0].embedding_dim
        model = FastCorefRanker(
            embedding_dim=embedding_dim, hidden_dim=HIDDEN_DIM, max_distance_bins=MAX_DISTANCE_BINS, device="cpu"
        )
        train_ranker(model, train_examples, args.epochs, random.Random(args.seed))
        metrics = evaluate(model, dev_examples)
        masked_train = count_masked(model, train_examples)
        masked_dev = count_masked(model, dev_examples)
        logger.info("Masked mentions (every gold antecedent hard-masked): %d train, %d dev", masked_train, masked_dev)
        metrics |= {"masked_train_mentions": masked_train, "masked_dev_mentions": masked_dev}

    checkpoint = {
        "embedding_dim": embedding_dim,
        "hidden_dim": HIDDEN_DIM,
        "max_distance_bins": MAX_DISTANCE_BINS,
        "model_state_dict": {k: v.detach().cpu().clone() for k, v in model.state_dict().items()},
    }
    report = {"seed": args.seed, "inputs": [str(p) for p in inputs], **metrics}
    metrics_path = _write_outputs(args.output, checkpoint, report)
    logger.info("Dev antecedent accuracy %.4f; wrote %s and %s", metrics["dev_accuracy"], args.output, metrics_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
