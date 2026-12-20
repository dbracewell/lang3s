"""On-disk cache of coreference ranker training features, so retraining skips the annotation pipeline run.

Each document's post-sieve and pre-sieve ``TrainingExample`` (each ``None`` when it has no anaphor with candidates), its
gold and dropped mention counts and its per-kind gold mention counts are stored as ``<key>.pt`` under the cache
directory. The key (``cache_key``) hashes the document id, source, text and clusters together with the feature
fingerprint (``feature_fingerprint``): the ``lang3s.nlp.pipeline.coref`` source and data files (including the bundled
``gender_data.json.gz``), ``lang3s.nlp.pipeline.core`` (the span-embedding back-fill), the heavy tagger's source files,
the spaCy model name and version, ``config.ner_model``, and the names, sizes and modification times of the files under
``config.models_dir/embedding`` and ``config.adapters_dir`` (the heavy tagger weights).

Entries hold only dicts, lists, ints, strings and tensors, are written atomically (temp file then ``os.replace``) and
are read with ``torch.load(weights_only=True)``. An unreadable or wrong-shaped entry is logged, deleted, and reported
as a miss. Entries are version 4: they hold the post-sieve ``example`` and the ``pre_sieve_example``, and the feature
batches hold ``emb`` and ``head_emb`` and the ``pos_idx``, ``ner_idx``, ``gender_idx``, ``det_idx`` and ``number_idx``
indices, so an entry of an older version is rebuilt.
"""

import hashlib
import importlib.metadata
import json
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import torch

import lang3s.nlp.pipeline.coref as _coref_package
from lang3s.core import config
from lang3s.nlp.pipeline.coref.ranker import CandidatePairs
from lang3s.training.coref.coref_corpora import CorefDocument

__all__ = [
    "ANAPHOR_KINDS",
    "COREF_PACKAGE_DIR",
    "GOLD_KINDS",
    "HEAVY_TAGGER_DIR",
    "PIPELINE_CORE_FILE",
    "CachedDocument",
    "FeatureCache",
    "TrainingExample",
    "cache_key",
    "feature_fingerprint",
    "spacy_model_identity",
]

logger = logging.getLogger(__name__)

COREF_PACKAGE_DIR: Path = Path(_coref_package.__file__).resolve().parent
"""Directory of the ``lang3s.nlp.pipeline.coref`` package, whose source and data files shape the features."""

PIPELINE_CORE_FILE: Path = COREF_PACKAGE_DIR.parent / "core.py"
"""The ``lang3s.nlp.pipeline.core`` module, whose span-embedding back-fill shapes the mention embeddings."""

HEAVY_TAGGER_DIR: Path = COREF_PACKAGE_DIR.parent / "heavy_tagger"
"""Directory of the ``lang3s.nlp.pipeline.heavy_tagger`` package, whose tags shape the sieve mentions."""

_FINGERPRINT_SUFFIXES = (".py", ".txt", ".gz")
_ENTRY_VERSION = 4
_ENTRY_KEYS = frozenset({"version", "gold_total", "dropped", "gold_counts", "example", "pre_sieve_example"})
_GOLD_COUNT_KEYS = frozenset({"aligned", "dropped"})

ANAPHOR_KINDS = ("entity", "nominal")
"""Kinds of the anaphors the neural pass scores (pronouns are never anaphors)."""

GOLD_KINDS = ("entity", "nominal", "pronoun")
"""Kinds of gold mentions counted as aligned or dropped."""
_BATCH_KEYS = frozenset({"emb", "head_emb", "pos_idx", "ner_idx", "gender_idx", "det_idx", "number_idx"})
_EMBEDDING_KEYS = ("emb", "head_emb")
_INTEGER_DTYPES = frozenset({torch.uint8, torch.int8, torch.int16, torch.int32, torch.int64})


@dataclass
class TrainingExample:
    """One document's candidate pairs and, per anaphor, its pair indices, gold score positions, gender and kind."""

    source: str
    pairs: CandidatePairs
    targets: list[tuple[torch.Tensor, torch.Tensor, set[int]]]
    gender_idx: list[int]
    embedding_dim: int
    kinds: list[str]


@dataclass
class CachedDocument:
    """A document's post-sieve and pre-sieve training examples (each ``None`` without anaphors) and gold mention counts.

    ``example`` is built from the post-sieve state (what the neural pass scores), ``pre_sieve_example`` from a state in
    which every mention is its own cluster. ``gold_counts`` maps each of ``GOLD_KINDS`` to
    ``{"aligned": n, "dropped": n}``.
    """

    example: TrainingExample | None
    pre_sieve_example: TrainingExample | None
    gold_total: int
    dropped: int
    gold_counts: dict[str, dict[str, int]]


# --------------------------------------------------------------------------------------------------------------------
# Keys
# --------------------------------------------------------------------------------------------------------------------


def spacy_model_identity() -> tuple[str, str | None]:
    """The English spaCy model name and its installed version (``None`` when it is not installed)."""
    from lang3s.nlp.pipeline.spacy import SPACY_MODELS

    name = SPACY_MODELS["en"]
    try:
        version: str | None = importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        version = None
    return name, version


def _update(digest: Any, label: str, data: bytes) -> None:
    """Feed a labelled, length-prefixed record so adjacent records cannot run together."""
    header = f"{label}:{len(data)}:".encode()
    digest.update(header)
    digest.update(data)


def feature_fingerprint() -> str:
    """Hex digest of everything besides the document itself that shapes its training features."""
    digest = hashlib.sha256()
    package_dir = Path(COREF_PACKAGE_DIR)
    for path in sorted(package_dir.iterdir(), key=lambda p: p.name):
        if path.is_file() and path.name.endswith(_FINGERPRINT_SUFFIXES):
            _update(digest, f"coref/{path.name}", path.read_bytes())

    _update(digest, "pipeline/core.py", Path(PIPELINE_CORE_FILE).read_bytes())
    tagger_dir = Path(HEAVY_TAGGER_DIR)
    for path in sorted(tagger_dir.iterdir(), key=lambda p: p.name):
        if path.is_file() and path.suffix == ".py":
            _update(digest, f"heavy_tagger/{path.name}", path.read_bytes())

    _update(digest, "spacy", json.dumps(list(spacy_model_identity())).encode())
    _update(digest, "ner_model", str(config.ner_model).encode())
    _update(digest, "embedding", json.dumps(_file_stats(config.models_dir / "embedding")).encode())
    _update(digest, "adapters", json.dumps(_file_stats(config.adapters_dir)).encode())
    return digest.hexdigest()


def _file_stats(directory: Path) -> list[list[Any]]:
    """Relative name, size and modification time of every file under ``directory`` (empty when it is missing)."""
    files: list[list[Any]] = []
    if directory.is_dir():
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                stat = path.stat()
                files.append([path.relative_to(directory).as_posix(), stat.st_size, stat.st_mtime_ns])
    return sorted(files)


def cache_key(coref_doc: CorefDocument, fingerprint: str) -> str:
    """SHA-256 hex digest of the document's id, source, text and clusters, and the feature fingerprint."""
    payload = {
        "doc_id": coref_doc.doc_id,
        "source": coref_doc.source,
        "text": coref_doc.text,
        "clusters": [[[int(start), int(end)] for start, end in cluster] for cluster in coref_doc.clusters],
        "fingerprint": fingerprint,
    }
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------------------------------------------------
# Encoding
# --------------------------------------------------------------------------------------------------------------------


class _CorruptEntry(ValueError):
    pass


def _encode_example(example: TrainingExample | None) -> dict[str, Any] | None:
    if example is None:
        return None
    pairs = example.pairs
    return {
        "source": example.source,
        "embedding_dim": int(example.embedding_dim),
        "gender_idx": [int(g) for g in example.gender_idx],
        "kinds": list(example.kinds),
        "mention_batch": dict(pairs.mention_batch),
        "candidate_batch": dict(pairs.candidate_batch),
        "distances": pairs.distances,
        "routing": [[int(i), [int(j) for j in indices]] for i, indices in pairs.routing.items()],
        "targets": [[indices, gold, sorted(int(g) for g in gold_set)] for indices, gold, gold_set in example.targets],
    }


def _encode(entry: CachedDocument) -> dict[str, Any]:
    return {
        "version": _ENTRY_VERSION,
        "gold_total": int(entry.gold_total),
        "dropped": int(entry.dropped),
        "gold_counts": {kind: {key: int(n) for key, n in counts.items()} for kind, counts in entry.gold_counts.items()},
        "example": _encode_example(entry.example),
        "pre_sieve_example": _encode_example(entry.pre_sieve_example),
    }


def _expect(condition: bool, what: str) -> None:
    if not condition:
        raise _CorruptEntry(what)


def _int(value: Any, what: str) -> int:
    _expect(isinstance(value, int) and not isinstance(value, bool), f"{what} is not an int")
    return int(value)


def _ints(value: Any, what: str) -> list[int]:
    return [_int(v, what) for v in _list(value, what)]


def _tensor(value: Any, what: str) -> torch.Tensor:
    _expect(isinstance(value, torch.Tensor), f"{what} is not a tensor")
    return value


def _index_vector(value: Any, what: str) -> torch.Tensor:
    """A 1-D integer tensor of non-negative values."""
    tensor = _tensor(value, what)
    _expect(tensor.dim() == 1, f"{what} is not 1-D")
    _expect(tensor.dtype in _INTEGER_DTYPES, f"{what} is not an integer tensor")
    _expect(bool((tensor >= 0).all()), f"{what} has a negative value")
    return tensor


def _batch(value: Any, embedding_dim: int, what: str) -> dict[str, torch.Tensor]:
    """A feature batch: 2-D float ``emb`` and ``head_emb`` of width ``embedding_dim`` and 1-D index tensors, all with
    as many rows."""
    _expect(isinstance(value, dict), f"{what} is not a dict")
    _expect(set(value) == _BATCH_KEYS, f"{what} has unexpected keys")
    batch: dict[str, torch.Tensor] = {}
    for key in _EMBEDDING_KEYS:
        tensor = _tensor(value[key], f"{what}.{key}")
        _expect(tensor.dim() == 2 and tensor.dtype.is_floating_point, f"{what}.{key} is not a 2-D floating tensor")
        _expect(tensor.shape[1] == embedding_dim, f"{what}.{key} width is not embedding_dim")
        batch[key] = tensor
    emb = batch["emb"]
    _expect(batch["head_emb"].shape[0] == emb.shape[0], f"{what}.head_emb rows do not match emb rows")
    for key in sorted(_BATCH_KEYS - set(_EMBEDDING_KEYS)):
        tensor = _index_vector(value[key], f"{what}.{key}")
        _expect(tensor.shape[0] == emb.shape[0], f"{what}.{key} rows do not match emb rows")
        batch[key] = tensor
    return batch


def _expect_str(value: Any, what: str) -> str:
    _expect(isinstance(value, str), f"{what} is not a string")
    return value


def _list(value: Any, what: str) -> list[Any]:
    _expect(isinstance(value, list), f"{what} is not a list")
    return value


def _pair(value: Any, size: int, what: str) -> list[Any]:
    _expect(isinstance(value, list) and len(value) == size, f"{what} is not a list of {size}")
    return value


def _decode_target(item: Any, n_pairs: int) -> tuple[torch.Tensor, torch.Tensor, set[int]]:
    """Pair indices in ``[0, n_pairs)`` and non-empty gold positions in ``[0, len(indices)]`` (0 is the dummy)."""
    indices, gold, gold_set = _pair(item, 3, "target")
    indices = _index_vector(indices, "target indices")
    _expect(bool((indices < n_pairs).all()), "target indices are out of range")
    gold = _index_vector(gold, "target gold")
    _expect(gold.shape[0] > 0, "target gold is empty")
    _expect(bool((gold <= indices.shape[0]).all()), "target gold is out of range")
    gold_positions = set(_ints(gold_set, "gold"))
    _expect(gold_positions == {int(g) for g in gold.tolist()}, "target gold set disagrees with target gold")
    return indices, gold, gold_positions


def _decode_example(value: Any) -> TrainingExample:
    _expect(isinstance(value, dict), "example is not a dict")
    embedding_dim = _int(value.get("embedding_dim"), "embedding_dim")
    _expect(embedding_dim > 0, "embedding_dim is not positive")
    mention_batch = _batch(value.get("mention_batch"), embedding_dim, "mention_batch")
    candidate_batch = _batch(value.get("candidate_batch"), embedding_dim, "candidate_batch")
    distances = _index_vector(value.get("distances"), "distances")
    n_pairs = int(distances.shape[0])
    _expect(
        mention_batch["emb"].shape[0] == candidate_batch["emb"].shape[0] == n_pairs,
        "mention, candidate and distance rows differ",
    )
    routing: dict[int, list[int]] = {}
    for item in _list(value.get("routing"), "routing"):
        index, indices = _pair(item, 2, "routing entry")
        pair_indices = _ints(indices, "routing indices")
        _expect(all(0 <= j < n_pairs for j in pair_indices), "routing indices are out of range")
        routing[_int(index, "routing key")] = pair_indices
    targets = [_decode_target(item, n_pairs) for item in _list(value.get("targets"), "targets")]
    gender_idx = _ints(value.get("gender_idx"), "gender_idx")
    kinds = [_expect_str(kind, "kind") for kind in _list(value.get("kinds"), "kinds")]
    _expect(all(kind in ANAPHOR_KINDS for kind in kinds), "kinds has an unknown kind")
    _expect(
        len(targets) == len(gender_idx) == len(kinds) == len(routing), "targets, gender_idx, kinds and routing differ"
    )
    pairs = CandidatePairs(
        mention_batch=mention_batch,
        candidate_batch=candidate_batch,
        distances=distances,
        routing=routing,
    )
    return TrainingExample(
        source=_expect_str(value.get("source"), "source"),
        pairs=pairs,
        targets=targets,
        gender_idx=gender_idx,
        embedding_dim=embedding_dim,
        kinds=kinds,
    )


def _decode_gold_counts(value: Any) -> dict[str, dict[str, int]]:
    _expect(isinstance(value, dict) and set(value) == set(GOLD_KINDS), "gold_counts does not have every kind")
    counts: dict[str, dict[str, int]] = {}
    for kind in GOLD_KINDS:
        item = value[kind]
        _expect(isinstance(item, dict) and set(item) == _GOLD_COUNT_KEYS, f"gold_counts.{kind} has unexpected keys")
        counts[kind] = {key: _int(item[key], f"gold_counts.{kind}.{key}") for key in sorted(_GOLD_COUNT_KEYS)}
        _expect(all(n >= 0 for n in counts[kind].values()), f"gold_counts.{kind} has a negative count")
    return counts


def _decode(value: Any) -> CachedDocument:
    _expect(isinstance(value, dict), "entry is not a dict")
    _expect(value.get("version") == _ENTRY_VERSION, "entry has an unknown version")
    _expect(set(value) == _ENTRY_KEYS, "entry has unexpected keys")
    gold_total = _int(value["gold_total"], "gold_total")
    dropped = _int(value["dropped"], "dropped")
    _expect(gold_total >= 0, "gold_total is negative")
    _expect(0 <= dropped <= gold_total, "dropped is outside [0, gold_total]")
    gold_counts = _decode_gold_counts(value["gold_counts"])
    example = value["example"]
    pre_sieve_example = value["pre_sieve_example"]
    return CachedDocument(
        example=None if example is None else _decode_example(example),
        pre_sieve_example=None if pre_sieve_example is None else _decode_example(pre_sieve_example),
        gold_total=gold_total,
        dropped=dropped,
        gold_counts=gold_counts,
    )


# --------------------------------------------------------------------------------------------------------------------
# Cache
# --------------------------------------------------------------------------------------------------------------------


class FeatureCache:
    """A directory of ``<key>.pt`` entries, one per document."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)

    def _path(self, key: str) -> Path:
        return self.directory / f"{key}.pt"

    def load(self, key: str) -> CachedDocument | None:
        """Return the entry for ``key``, or ``None`` on a miss; an unreadable entry is discarded and is a miss."""
        path = self._path(key)
        if not path.is_file():
            return None
        try:
            return _decode(torch.load(path, map_location="cpu", weights_only=True))
        except Exception as exc:  # any unreadable entry is rebuilt, never fatal
            logger.warning("Discarding corrupt feature cache entry %s: %s", path.name, exc)
            try:
                path.unlink(missing_ok=True)
            except OSError as unlink_error:
                logger.warning("Could not delete the corrupt entry %s: %s", path.name, unlink_error)
            return None

    def store(self, key: str, entry: CachedDocument) -> None:
        """Write ``entry`` to a temp file in the cache directory, then move it into place."""
        self.directory.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=self.directory, prefix=f".{key}.", suffix=".tmp")
        os.close(fd)
        temp = Path(name)
        try:
            torch.save(_encode(entry), temp)
            os.replace(temp, self._path(key))
        finally:
            temp.unlink(missing_ok=True)
