"""Story 128: cache coref ranker training features between runs.

``lang3s.training.coref.feature_cache`` stores each document's ``TrainingExample`` and its gold and dropped mention
counts under a key built from the document (id, source, text, clusters) and a feature fingerprint (the
``lang3s.nlp.pipeline.coref`` source and data files, including the bundled ``gender_data.json.gz``, the spaCy model
identity, ``config.ner_model``, and the files under ``config.models_dir / "embedding"``). ``train_coref_ranker`` gains
``--cache-dir`` and ``--no-cache``.

Story 129 (AC4): the fingerprint also covers ``lang3s.nlp.pipeline.core`` (the span-embedding back-fill, file
``PIPELINE_CORE_FILE``), the heavy tagger package's ``.py`` files (``HEAVY_TAGGER_DIR``) and the names, sizes and
modification times of the files under ``config.adapters_dir`` (the heavy tagger weights). The entry version is 2: an
entry in the old format (version 1) is discarded and rebuilt. Entries carry the anaphor ``kinds`` of each example
(``"entity"`` or ``"nominal"``) and the per-kind ``gold_counts`` (``{"aligned": n, "dropped": n}`` for ``"entity"``,
``"nominal"`` and ``"pronoun"``).

Story 130 (AC5): the feature batches also hold ``det_idx`` and ``number_idx`` (1-D non-negative integer tensors) and
``head_emb`` (a 2-D floating tensor of width ``embedding_dim``, as many rows as ``emb``), and the entry version is 3:
version-2 entries (story 129 batches without these keys) are discarded and rebuilt.

Story 142 (AC1, AC5): ``CachedDocument`` gains ``pre_sieve_example`` (the document's pre-sieve ``TrainingExample``,
``None`` without pre-sieve anaphors), stored next to ``example`` (the post-sieve example), and the entry version is 4:
version-3 entries (post-sieve examples only) are discarded and rebuilt. Existing round-trip tests construct
``CachedDocument`` with ``pre_sieve_example=None``, and the version assertions read 4.

Offline, like ``test_train_coref_ranker``: the embedder is a deterministic fake, NER is a fake pipeline step, spaCy
tokenization uses the locked ``en_core_web_sm`` dependency, and ``config.root_dir`` points under ``tmp_path``. The
modules under test are imported inside each test, so a missing module fails each test rather than collection.
"""

from __future__ import annotations

import argparse
import gzip
import json
import logging
import os
import re
import runpy
import shutil
import sys
import zlib
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import torch

from lang3s.core import config
from lang3s.nlp.embedding import EmbeddingResult, SentenceTokenMapping
from lang3s.nlp.pipeline.coref.gender_lexicon import get_gender_lexicon
from lang3s.nlp.pipeline.typedefs import PipelineDocument

DIM = 8
TRAINING_README = Path(__file__).resolve().parents[1] / "README.md"


def _trainer() -> Any:
    import lang3s.training.coref.train_coref_ranker as trainer

    return trainer


def _cache() -> Any:
    import lang3s.training.coref.feature_cache as feature_cache

    return feature_cache


# --------------------------------------------------------------------------------------------------------------------
# Fakes (copied from test_train_coref_ranker): embedder, NER step, pipeline spies
# --------------------------------------------------------------------------------------------------------------------

FEMALE = ("Alice", "Carol", "Erin", "Grace", "Ivy", "Kate", "Mary")
MALE = ("Bob", "Dan", "Frank", "Henry", "Jack", "Liam", "Tom")
PLACES = ("Paris",)
PRONOUNS = ("she", "he")


def _vec(word: str) -> np.ndarray:
    rng = np.random.default_rng(zlib.crc32(word.lower().encode("utf-8")))
    return rng.standard_normal(DIM).astype(np.float32)


class FakeEmbedder:
    """Deterministic word vectors keyed by the lowercased word; never loads a transformer."""

    def __init__(self) -> None:
        self.model = SimpleNamespace(eval=lambda: None)

    def __call__(self, sentences: list[list[str]], is_split_into_words: bool = True, **_: Any) -> EmbeddingResult:
        words = [
            np.stack([_vec(w) for w in sent]) if sent else np.zeros((0, DIM), dtype=np.float32) for sent in sentences
        ]
        return EmbeddingResult(
            word_embeddings=words,
            sentence_embeddings=[w.mean(axis=0) if len(w) else np.zeros(DIM, dtype=np.float32) for w in words],
            token_embeddings=words,
            mapping=[SentenceTokenMapping(token_count=len(s), word_ids=list(range(len(s)))) for s in sentences],
        )


def fake_ner_step(docs: list[PipelineDocument], tasks: Iterable[str] | None = None) -> None:
    """Tag known first names as Person, known places as GPE, and person pronouns as Person."""
    for pdoc in docs:
        doc = pdoc.document if isinstance(pdoc, PipelineDocument) else pdoc
        for token in list(doc.text.tokens):
            if token.content in FEMALE + MALE:
                value = "Person"
            elif token.content in PLACES:
                value = "GPE"
            elif token.content.lower() in PRONOUNS:
                value = "Person"
            else:
                continue
            doc.text.add_annotation(
                content=token.content,
                type_="entity",
                value=value,
                start=token.start,
                end=token.end,
                source="ner@fake",
                sentence_index=token.sentence_index,
                embedding=token.embedding,
            )
        doc.text.clear_cache()


class SpyPipeline:
    """Wrap a pipeline and record the doc ids of every file passed through it."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.doc_ids: list[str] = []

    def __call__(self, files: Any, *args: Any, **kwargs: Any) -> Any:
        files = list(files)
        self.doc_ids.extend(f.doc_id for f in files)
        return self.inner(files, *args, **kwargs)


class ExplodingPipeline:
    """A pipeline that must never be called (every document should come from the cache)."""

    def __call__(self, *_: Any, **__: Any) -> Any:
        raise AssertionError("the pipeline was called although every document should be a cache hit")


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Deterministic fake embedder; ``config.root_dir`` (and so ``models_dir``) under ``tmp_path``."""
    monkeypatch.setattr("lang3s.nlp.pipeline.core.Embedder", FakeEmbedder)
    monkeypatch.setattr(config, "root_dir", tmp_path / "offline-root")
    get_gender_lexicon.cache_clear()
    yield
    get_gender_lexicon.cache_clear()


@pytest.fixture
def pipeline() -> Any:
    from lang3s.nlp.pipeline.core import build_pipeline

    return build_pipeline(steps=[fake_ner_step])


# --------------------------------------------------------------------------------------------------------------------
# Corpus fixtures
# --------------------------------------------------------------------------------------------------------------------

PAIRS = [("Alice", "Bob"), ("Carol", "Dan"), ("Erin", "Frank"), ("Grace", "Henry"), ("Ivy", "Jack"), ("Kate", "Liam")]


def _jsonl_record(a: str, b: str) -> dict[str, Any]:
    return {
        "generated_text": (
            f'<m c="1">{a}</m> met <m c="2">{b}</m> in <m c="3">Paris</m>. '
            f'<m c="1">{a}</m> thanked <m c="2">{b}</m>. '
            # Story 129: the sieves link the repeated names; "The city" is the anaphor the neural pass scores.
            f'<m c="3">The city</m> was busy. '
            f'Later <m c="2">{b}</m> called <m c="1">{a}</m> and <m c="1">she</m> smiled.'
        )
    }


def _jsonl_record_untagged_paris(a: str, b: str) -> dict[str, Any]:
    """Same plain text as ``_jsonl_record(a, b)``, but Paris is not a mention: only the clusters differ."""
    return {
        "generated_text": (
            f'<m c="1">{a}</m> met <m c="2">{b}</m> in Paris. '
            f'<m c="1">{a}</m> thanked <m c="2">{b}</m>. '
            f'<m c="3">The city</m> was busy. '
            f'Later <m c="2">{b}</m> called <m c="1">{a}</m> and <m c="1">she</m> smiled.'
        )
    }


ONTOGUM = """\
0\tMary\t(1)
1\tmet\t_
2\tTom\t(2)
3\t.\t_
0\tMary\t(1)
1\tthanked\t_
2\tTom\t(2)
3\t.\t_
0\tTom\t(2)
1\tleft\t_
2\tParis\t(3)
3\t.\t_
"""


def _write_news(path: Path, records: Sequence[dict[str, Any]], prefix: str = "") -> None:
    path.write_text(prefix + "".join(json.dumps(r) + "\n" for r in records))


@pytest.fixture
def corpus_dir(tmp_path: Path) -> Path:
    data = tmp_path / "corpus"
    data.mkdir()
    _write_news(data / "news.jsonl", [_jsonl_record(a, b) for a, b in PAIRS])
    (data / "GUM_fixture.conll").write_text(ONTOGUM)
    return data


@pytest.fixture
def inputs(corpus_dir: Path) -> list[Path]:
    return [corpus_dir / "news.jsonl", corpus_dir / "GUM_fixture.conll"]


ALL_DOC_IDS = {f"news:{i}" for i in range(1, len(PAIRS) + 1)} | {"GUM_fixture"}
N_DOCS = len(ALL_DOC_IDS)


def _args(inputs: Sequence[Path], output: Path, *extra: str, seed: int = 7) -> list[str]:
    argv: list[str] = []
    for path in inputs:
        argv += ["--input", str(path)]
    return [*argv, "--output", str(output), "--epochs", "1", "--seed", str(seed), "--dev-fraction", "0.5", *extra]


def _run(inputs: Sequence[Path], output: Path, *extra: str, pipeline: Any, seed: int = 7) -> int:
    output.parent.mkdir(parents=True, exist_ok=True)
    return _trainer().main(_args(inputs, output, *extra, seed=seed), pipeline=pipeline)


def _metrics(output: Path) -> dict[str, Any]:
    return json.loads(Path(f"{output}.metrics.json").read_text())


def _state_dict(output: Path) -> dict[str, torch.Tensor]:
    return torch.load(output, map_location="cpu", weights_only=True)["model_state_dict"]


def _assert_same_state(a: dict[str, torch.Tensor], b: dict[str, torch.Tensor]) -> None:
    assert set(a) == set(b)
    for key in a:
        assert torch.equal(a[key], b[key]), key


def _cache_counts(caplog: pytest.LogCaptureFixture) -> tuple[int, int]:
    """Sum the ``N hits`` / ``M misses`` figures of every log line that mentions the cache."""
    hits = misses = 0
    found = False
    for record in caplog.records:
        message = record.getMessage()
        if "cache" not in message.lower():
            continue
        hit = re.search(r"(\d+)\s+hits?\b", message)
        miss = re.search(r"(\d+)\s+miss(?:es)?\b", message)
        if hit and miss:
            hits += int(hit.group(1))
            misses += int(miss.group(1))
            found = True
    assert found, "no log line reports the feature cache hits and misses"
    return hits, misses


def _dropped_line(caplog: pytest.LogCaptureFixture) -> str:
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Dropped")]
    assert lines, "no 'Dropped ... of ... gold mentions' log line"
    return lines[-1]


def _discard_logged(caplog: pytest.LogCaptureFixture) -> bool:
    return any("discard" in r.getMessage().lower() or "corrupt" in r.getMessage().lower() for r in caplog.records)


def _entries(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.pt")) if directory.exists() else []


@pytest.fixture
def cache_dir(tmp_path: Path) -> Path:
    return tmp_path / "feature-cache"


@pytest.fixture
def warm(
    pipeline: Any, inputs: list[Path], cache_dir: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> Callable[[], None]:
    """Run once with ``--cache-dir`` so every document is cached, then clear the captured log."""

    def _warm() -> None:
        caplog.set_level(logging.INFO)
        assert _run(inputs, tmp_path / "warm" / "coref.pt", "--cache-dir", str(cache_dir), pipeline=pipeline) == 0
        assert len(_entries(cache_dir)) == N_DOCS
        caplog.clear()

    return _warm


# --------------------------------------------------------------------------------------------------------------------
# AC1: CLI flags
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_help_lists_cache_dir_and_no_cache(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    monkeypatch.setattr(sys, "argv", ["train_coref_ranker", "--help"])

    with pytest.raises(SystemExit) as exc:
        runpy.run_module("lang3s.training.coref.train_coref_ranker", run_name="__main__")

    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "--cache-dir" in out
    assert "--no-cache" in out


# --------------------------------------------------------------------------------------------------------------------
# AC1 / AC5: a miss then a hit
# --------------------------------------------------------------------------------------------------------------------


def test_first_run_misses_every_document_and_writes_entries(
    pipeline: Any, inputs: list[Path], cache_dir: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.INFO)
    spy = SpyPipeline(pipeline)

    assert _run(inputs, tmp_path / "out" / "coref.pt", "--cache-dir", str(cache_dir), pipeline=spy) == 0

    assert _cache_counts(caplog) == (0, N_DOCS)
    assert set(spy.doc_ids) == ALL_DOC_IDS
    assert len(_entries(cache_dir)) == N_DOCS


def test_second_run_hits_every_document_without_calling_the_pipeline(
    pipeline: Any, inputs: list[Path], cache_dir: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.INFO)
    first = tmp_path / "first" / "coref.pt"
    second = tmp_path / "second" / "coref.pt"
    assert _run(inputs, first, "--cache-dir", str(cache_dir), pipeline=pipeline) == 0
    first_dropped = _dropped_line(caplog)
    caplog.clear()

    assert _run(inputs, second, "--cache-dir", str(cache_dir), pipeline=ExplodingPipeline()) == 0

    assert _cache_counts(caplog) == (N_DOCS, 0)
    assert _dropped_line(caplog) == first_dropped
    assert _metrics(second) == _metrics(first)


def test_fully_cached_run_does_not_build_the_default_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    warm: Callable[[], None],
    inputs: list[Path],
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    warm()

    def no_build(*_: Any, **__: Any) -> Any:
        raise AssertionError("the default pipeline was built although every document is cached")

    monkeypatch.setattr("lang3s.nlp.pipeline.core.build_pipeline", no_build)
    output = tmp_path / "default" / "coref.pt"
    output.parent.mkdir(parents=True)

    assert _trainer().main(_args(inputs, output, "--cache-dir", str(cache_dir))) == 0
    assert _cache_counts(caplog) == (N_DOCS, 0)


def test_default_cache_dir_is_under_root_dir(pipeline: Any, inputs: list[Path], tmp_path: Path):
    default_dir = config.root_dir / "cache" / "coref_features"

    assert _run(inputs, tmp_path / "out" / "coref.pt", pipeline=pipeline) == 0

    assert len(_entries(default_dir)) == N_DOCS


def test_default_cache_dir_is_read_on_the_second_run(
    pipeline: Any, inputs: list[Path], tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.INFO)
    assert _run(inputs, tmp_path / "a" / "coref.pt", pipeline=pipeline) == 0
    caplog.clear()

    assert _run(inputs, tmp_path / "b" / "coref.pt", pipeline=ExplodingPipeline()) == 0
    assert _cache_counts(caplog) == (N_DOCS, 0)


# --------------------------------------------------------------------------------------------------------------------
# AC2 / AC5: changing a document rebuilds only that document
# --------------------------------------------------------------------------------------------------------------------


def _rerun(
    pipeline: Any, inputs: Sequence[Path], cache_dir: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> SpyPipeline:
    spy = SpyPipeline(pipeline)
    assert _run(inputs, tmp_path / "rerun" / "coref.pt", "--cache-dir", str(cache_dir), pipeline=spy) == 0
    return spy


def test_changed_text_rebuilds_that_document(
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    corpus_dir: Path,
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    warm()
    _write_news(corpus_dir / "news.jsonl", [_jsonl_record("Mary", "Tom"), *(_jsonl_record(a, b) for a, b in PAIRS[1:])])

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert spy.doc_ids == ["news:1"]
    assert _cache_counts(caplog) == (N_DOCS - 1, 1)


def test_changed_clusters_rebuild_that_document(
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    corpus_dir: Path,
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    warm()
    records = [_jsonl_record(a, b) for a, b in PAIRS]
    records[1] = _jsonl_record_untagged_paris(*PAIRS[1])
    _write_news(corpus_dir / "news.jsonl", records)

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert spy.doc_ids == ["news:2"]
    assert _cache_counts(caplog) == (N_DOCS - 1, 1)


def test_changed_source_rebuilds_that_document(
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    corpus_dir: Path,
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    warm()
    records = [_jsonl_record(a, b) for a, b in PAIRS]
    records[2] = {**records[2], "source": "wikinews"}
    _write_news(corpus_dir / "news.jsonl", records)

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert spy.doc_ids == ["news:3"]
    assert _cache_counts(caplog) == (N_DOCS - 1, 1)


def test_changed_doc_id_from_a_renamed_file_rebuilds_that_document(
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    corpus_dir: Path,
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    warm()
    renamed = corpus_dir / "GUM_renamed.conll"
    (corpus_dir / "GUM_fixture.conll").rename(renamed)

    spy = _rerun(pipeline, [inputs[0], renamed], cache_dir, tmp_path, caplog)

    assert spy.doc_ids == ["GUM_renamed"]
    assert _cache_counts(caplog) == (N_DOCS - 1, 1)


def test_changed_doc_ids_from_shifted_lines_rebuild_those_documents(
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    corpus_dir: Path,
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    """A leading blank line shifts every JSONL line number, so every JSONL doc id changes but no text does."""
    warm()
    _write_news(corpus_dir / "news.jsonl", [_jsonl_record(a, b) for a, b in PAIRS], prefix="\n")

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert set(spy.doc_ids) == {f"news:{i}" for i in range(2, len(PAIRS) + 2)}
    assert _cache_counts(caplog) == (1, len(PAIRS))


# --------------------------------------------------------------------------------------------------------------------
# AC2 / AC5: changing the feature fingerprint rebuilds every document
# --------------------------------------------------------------------------------------------------------------------


def _models_dir() -> Path:
    return config.models_dir


def _change_spacy_version(monkeypatch: pytest.MonkeyPatch) -> None:
    name, _ = _cache().spacy_model_identity()
    monkeypatch.setattr(_cache(), "spacy_model_identity", lambda: (name, "999.0.0-test"))


def _change_ner_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "ner_model", "example/other-ner-model")


def _change_embedding_added(monkeypatch: pytest.MonkeyPatch) -> None:
    embedding = _models_dir() / "embedding"
    embedding.mkdir(parents=True, exist_ok=True)
    (embedding / "model.safetensors").write_bytes(b"weights")


def _change_adapter_added(monkeypatch: pytest.MonkeyPatch) -> None:
    """Story 129: new heavy tagger weights under ``config.adapters_dir``."""
    adapter = config.adapters_dir / "pos"
    adapter.mkdir(parents=True, exist_ok=True)
    (adapter / "adapter_model.safetensors").write_bytes(b"adapter weights")


@pytest.mark.parametrize(
    "change",
    [_change_spacy_version, _change_ner_model, _change_embedding_added, _change_adapter_added],
    ids=["spacy-version", "ner-model", "embedding-file-added", "heavy-tagger-adapter-added"],
)
def test_fingerprint_change_rebuilds_every_document(
    change: Callable[[pytest.MonkeyPatch], None],
    monkeypatch: pytest.MonkeyPatch,
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    warm()
    change(monkeypatch)
    get_gender_lexicon.cache_clear()

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert set(spy.doc_ids) == ALL_DOC_IDS
    assert _cache_counts(caplog) == (0, N_DOCS)


def test_changed_embedding_file_rebuilds_every_document(
    pipeline: Any,
    inputs: list[Path],
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    warm: Callable[[], None],
):
    embedding = _models_dir() / "embedding"
    embedding.mkdir(parents=True)
    weights = embedding / "model.safetensors"
    weights.write_bytes(b"weights")
    os.utime(weights, ns=(1_000_000_000, 1_000_000_000))
    warm()
    weights.write_bytes(b"retrained weights")
    os.utime(weights, ns=(2_000_000_000, 2_000_000_000))

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert set(spy.doc_ids) == ALL_DOC_IDS
    assert _cache_counts(caplog) == (0, N_DOCS)


@pytest.fixture
def coref_copy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[], Path]:
    """Make a tmp copy of the ``lang3s.nlp.pipeline.coref`` package and patch it in as ``COREF_PACKAGE_DIR``.

    Returned as a callable so the module under test is imported in the test body, not during setup.
    """

    def _copy() -> Path:
        import lang3s.nlp.pipeline.coref as coref

        copy = tmp_path / "coref-copy"
        shutil.copytree(Path(coref.__file__).parent, copy, ignore=shutil.ignore_patterns("__pycache__"))
        monkeypatch.setattr(_cache(), "COREF_PACKAGE_DIR", copy)
        return copy

    return _copy


def test_changed_coref_source_file_rebuilds_every_document(
    coref_copy: Callable[[], Path],
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    copy = coref_copy()
    warm()
    with (copy / "ranker.py").open("a", encoding="utf-8") as handle:
        handle.write("\n# feature change\n")

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert set(spy.doc_ids) == ALL_DOC_IDS
    assert _cache_counts(caplog) == (0, N_DOCS)


@pytest.fixture
def core_copy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[], Path]:
    """Story 129: a tmp copy of ``lang3s/nlp/pipeline/core.py`` patched in as ``PIPELINE_CORE_FILE``."""

    def _copy() -> Path:
        import lang3s.nlp.pipeline.core as core

        copy = tmp_path / "pipeline-core-copy" / "core.py"
        copy.parent.mkdir()
        shutil.copyfile(Path(core.__file__), copy)
        monkeypatch.setattr(_cache(), "PIPELINE_CORE_FILE", copy)
        return copy

    return _copy


@pytest.fixture
def heavy_tagger_copy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[], Path]:
    """Story 129: a tmp copy of the heavy tagger package patched in as ``HEAVY_TAGGER_DIR``."""

    def _copy() -> Path:
        import lang3s.nlp.pipeline.heavy_tagger as heavy_tagger

        copy = tmp_path / "heavy-tagger-copy"
        shutil.copytree(Path(heavy_tagger.__file__).parent, copy, ignore=shutil.ignore_patterns("__pycache__"))
        monkeypatch.setattr(_cache(), "HEAVY_TAGGER_DIR", copy)
        return copy

    return _copy


def test_changed_span_embedding_backfill_rebuilds_every_document(
    core_copy: Callable[[], Path],
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    copy = core_copy()
    warm()
    with copy.open("a", encoding="utf-8") as handle:
        handle.write("\n# back-fill change\n")

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert set(spy.doc_ids) == ALL_DOC_IDS
    assert _cache_counts(caplog) == (0, N_DOCS)


def test_changed_heavy_tagger_source_rebuilds_every_document(
    heavy_tagger_copy: Callable[[], Path],
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    copy = heavy_tagger_copy()
    warm()
    with (copy / "tagger.py").open("a", encoding="utf-8") as handle:
        handle.write("\n# tagger change\n")

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert set(spy.doc_ids) == ALL_DOC_IDS
    assert _cache_counts(caplog) == (0, N_DOCS)


# --------------------------------------------------------------------------------------------------------------------
# AC2: cache_key and feature_fingerprint, component by component
# --------------------------------------------------------------------------------------------------------------------


def _doc(**overrides: Any) -> Any:
    from lang3s.training.coref.coref_corpora import CorefDocument

    fields: dict[str, Any] = {
        "doc_id": "news:1",
        "source": "jsonl",
        "text": "Alice met Bob. She smiled.",
        "clusters": [[(0, 5), (15, 18)], [(10, 13)]],
    }
    return CorefDocument(**(fields | overrides))


def test_cache_key_is_a_stable_sha256_hex_digest():
    key = _cache().cache_key(_doc(), "fp")

    assert key == _cache().cache_key(_doc(), "fp")
    assert re.fullmatch(r"[0-9a-f]{64}", key)


@pytest.mark.parametrize(
    "overrides",
    [
        {"doc_id": "news:2"},
        {"source": "wikinews"},
        {"text": "Alice met Bob. She laughed."},
        {"clusters": [[(0, 5), (15, 18)]]},
        {"clusters": [[(0, 5)], [(10, 13), (15, 18)]]},
    ],
    ids=["doc_id", "source", "text", "clusters-dropped", "clusters-regrouped"],
)
def test_cache_key_changes_with_each_document_field(overrides: dict[str, Any]):
    assert _cache().cache_key(_doc(**overrides), "fp") != _cache().cache_key(_doc(), "fp")


def test_cache_key_changes_with_the_fingerprint():
    assert _cache().cache_key(_doc(), "fp-a") != _cache().cache_key(_doc(), "fp-b")


def test_coref_package_dir_is_the_coref_pipeline_package():
    import lang3s.nlp.pipeline.coref as coref

    assert Path(_cache().COREF_PACKAGE_DIR).resolve() == Path(coref.__file__).resolve().parent


def test_pipeline_core_file_is_the_pipeline_core_module():
    import lang3s.nlp.pipeline.core as core

    assert Path(_cache().PIPELINE_CORE_FILE).resolve() == Path(core.__file__).resolve()


def test_heavy_tagger_dir_is_the_heavy_tagger_package():
    import lang3s.nlp.pipeline.heavy_tagger as heavy_tagger

    assert Path(_cache().HEAVY_TAGGER_DIR).resolve() == Path(heavy_tagger.__file__).resolve().parent


def test_spacy_model_identity_names_the_english_model():
    from lang3s.nlp.pipeline.spacy import SPACY_MODELS

    name, version = _cache().spacy_model_identity()

    assert name == SPACY_MODELS["en"]
    assert version is None or isinstance(version, str)


def test_feature_fingerprint_is_a_stable_hex_digest():
    first = _cache().feature_fingerprint()

    assert first == _cache().feature_fingerprint()
    assert re.fullmatch(r"[0-9a-f]+", first)


@pytest.mark.parametrize("name", ["ranker.py", "person_nouns.txt", "group_nouns.txt", "gender_data.json.gz"])
def test_feature_fingerprint_changes_with_a_coref_package_file(coref_copy: Callable[[], Path], name: str):
    copy = coref_copy()
    before = _cache().feature_fingerprint()
    path = copy / name
    path.write_bytes(path.read_bytes() + b"\n")

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_changes_with_a_new_coref_source_file(coref_copy: Callable[[], Path]):
    copy = coref_copy()
    before = _cache().feature_fingerprint()
    (copy / "new_feature.py").write_text("X = 1\n")

    assert _cache().feature_fingerprint() != before


# --------------------------------------------------------------------------------------------------------------------
# Story 138 AC5: runtime coref modules shape the fingerprint; the ``eval/`` subpackage does not
# --------------------------------------------------------------------------------------------------------------------

RUNTIME_COREF_MODULES = ["sieve_state.py", "hybrid.py", "neural_examples.py", "mention_gender.py"]
EVAL_COREF_MODULES = ["benchmark.py", "conll_metrics.py", "coref_eval.py", "__init__.py"]


@pytest.mark.parametrize("name", RUNTIME_COREF_MODULES)
def test_ac5_feature_fingerprint_changes_with_a_runtime_coref_module(coref_copy: Callable[[], Path], name: str):
    copy = coref_copy()
    path = copy / name
    assert path.is_file(), f"story 138: runtime module {name} must sit directly in the coref package folder"
    before = _cache().feature_fingerprint()
    path.write_bytes(path.read_bytes() + b"\n# runtime change\n")

    assert _cache().feature_fingerprint() != before


@pytest.mark.parametrize("name", EVAL_COREF_MODULES)
def test_ac5_feature_fingerprint_ignores_a_change_under_eval(coref_copy: Callable[[], Path], name: str):
    copy = coref_copy()
    eval_dir = copy / "eval"
    eval_dir.mkdir(exist_ok=True)
    path = eval_dir / name
    path.write_text("# moved eval module\n")
    before = _cache().feature_fingerprint()
    path.write_bytes(path.read_bytes() + b"\n# benchmark change\n")

    assert _cache().feature_fingerprint() == before


def test_ac5_feature_fingerprint_ignores_a_new_module_under_eval(coref_copy: Callable[[], Path]):
    copy = coref_copy()
    assert not (copy / "eval").exists(), "story 146: eval/ moved to lang3s-training"
    eval_dir = copy / "eval"
    eval_dir.mkdir()
    before = _cache().feature_fingerprint()
    (eval_dir / "new_report.py").write_text("X = 1\n")

    assert _cache().feature_fingerprint() == before


def test_feature_fingerprint_reads_coref_package_dir_at_call_time(coref_copy: Callable[[], Path]):
    copy = coref_copy()
    copied = _cache().feature_fingerprint()
    (copy / "person_nouns.txt").write_text("teacher\n")
    edited = _cache().feature_fingerprint()

    assert edited != copied


def test_feature_fingerprint_changes_with_the_pipeline_core_file(core_copy: Callable[[], Path]):
    """Story 129 AC4: ``_backfill_span_embeddings`` lives in ``lang3s.nlp.pipeline.core``."""
    copy = core_copy()
    before = _cache().feature_fingerprint()
    copy.write_text(copy.read_text(encoding="utf-8").replace("_backfill_span_embeddings", "_backfill_spans"))

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_reads_the_pipeline_core_file_at_call_time(core_copy: Callable[[], Path]):
    copy = core_copy()
    before = _cache().feature_fingerprint()
    copy.write_bytes(copy.read_bytes() + b"\n")

    assert _cache().feature_fingerprint() != before


@pytest.mark.parametrize("name", ["tagger.py", "heads.py", "multi_task_transformer.py", "__init__.py"])
def test_feature_fingerprint_changes_with_a_heavy_tagger_source_file(heavy_tagger_copy: Callable[[], Path], name: str):
    copy = heavy_tagger_copy()
    before = _cache().feature_fingerprint()
    path = copy / name
    path.write_bytes(path.read_bytes() + b"\n")

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_changes_with_a_new_heavy_tagger_source_file(heavy_tagger_copy: Callable[[], Path]):
    copy = heavy_tagger_copy()
    before = _cache().feature_fingerprint()
    (copy / "new_head.py").write_text("X = 1\n")

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_works_without_an_adapters_dir():
    assert not config.adapters_dir.exists()

    assert re.fullmatch(r"[0-9a-f]+", _cache().feature_fingerprint())


@pytest.fixture
def adapter_file() -> Path:
    adapter = config.adapters_dir / "pos"
    adapter.mkdir(parents=True)
    path = adapter / "adapter_model.safetensors"
    path.write_bytes(b"adapter weights")
    os.utime(path, ns=(1_000_000_000, 1_000_000_000))
    return path


def test_feature_fingerprint_changes_when_an_adapter_file_is_added(adapter_file: Path):
    before = _cache().feature_fingerprint()
    (adapter_file.parent / "adapter_config.json").write_text("{}")

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_changes_with_an_adapter_file_size(adapter_file: Path):
    before = _cache().feature_fingerprint()
    adapter_file.write_bytes(b"retrained adapter weights")
    os.utime(adapter_file, ns=(1_000_000_000, 1_000_000_000))

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_changes_with_an_adapter_file_mtime(adapter_file: Path):
    before = _cache().feature_fingerprint()
    os.utime(adapter_file, ns=(2_000_000_000, 2_000_000_000))

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_changes_with_an_adapter_file_name(adapter_file: Path):
    before = _cache().feature_fingerprint()
    renamed = adapter_file.with_name("renamed.safetensors")
    adapter_file.rename(renamed)
    os.utime(renamed, ns=(1_000_000_000, 1_000_000_000))

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_tells_adapter_files_from_embedding_files():
    """The same file under ``adapters_dir`` or ``models_dir/embedding`` gives different digests."""
    adapter = config.adapters_dir / "model.safetensors"
    adapter.parent.mkdir(parents=True)
    adapter.write_bytes(b"weights")
    os.utime(adapter, ns=(1_000_000_000, 1_000_000_000))
    as_adapter = _cache().feature_fingerprint()
    embedding = _models_dir() / "embedding" / "model.safetensors"
    embedding.parent.mkdir(parents=True)
    adapter.rename(embedding)

    assert _cache().feature_fingerprint() != as_adapter


def _write_gender_data(path: Path, payload: dict[str, Any]) -> None:
    path.write_bytes(gzip.compress(json.dumps(payload).encode("utf-8"), mtime=0))


def test_feature_fingerprint_changes_when_the_bundled_gender_data_changes(coref_copy: Callable[[], Path]):
    """Story 131 AC3: a different valid bundled ``gender_data.json.gz`` changes the digest."""
    copy = coref_copy()
    bundled = copy / "gender_data.json.gz"
    _write_gender_data(bundled, {"given_names": {"priya": [0, 50, 0, 0]}, "heads": {}, "phrases": {}})
    before = _cache().feature_fingerprint()
    _write_gender_data(bundled, {"given_names": {"priya": [50, 0, 0, 0]}, "heads": {}, "phrases": {}})

    assert _cache().feature_fingerprint() != before


class _RecordingPath(Path):
    """A path that records every path derived from it (``/``, ``joinpath``, ``with_name``, ...) in ``derived``."""

    derived: list[str]

    def with_segments(self, *pathsegments: Any) -> Any:
        child = type(self)(*pathsegments)
        child.derived = self.derived
        self.derived.append(str(child))
        return child


def test_feature_fingerprint_builds_no_gender_path_under_models_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Story 131 AC3: the fingerprint derives no gender data path from ``config.models_dir``.

    ``config.models_dir`` still holds the embedding files, so it is replaced by a path that records every path built
    from it instead of being forbidden outright.
    """
    root = _RecordingPath(tmp_path / "recorded-models")
    root.derived = []
    monkeypatch.setattr(type(config), "models_dir", property(lambda _self: root))

    assert re.fullmatch(r"[0-9a-f]+", _cache().feature_fingerprint())
    gender_paths = [path for path in root.derived if "gender" in Path(path).name.lower()]
    assert gender_paths == [], f"feature_fingerprint() built gender data paths under models_dir: {gender_paths}"


def test_feature_fingerprint_changes_with_the_spacy_model_version(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(_cache(), "spacy_model_identity", lambda: ("en_core_web_sm", "3.8.0"))
    before = _cache().feature_fingerprint()
    monkeypatch.setattr(_cache(), "spacy_model_identity", lambda: ("en_core_web_sm", "3.9.0"))

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_changes_with_the_spacy_model_name(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(_cache(), "spacy_model_identity", lambda: ("en_core_web_sm", "3.8.0"))
    before = _cache().feature_fingerprint()
    monkeypatch.setattr(_cache(), "spacy_model_identity", lambda: ("en_core_web_trf", "3.8.0"))

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_changes_when_the_spacy_model_is_uninstalled(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(_cache(), "spacy_model_identity", lambda: ("en_core_web_sm", "3.8.0"))
    before = _cache().feature_fingerprint()
    monkeypatch.setattr(_cache(), "spacy_model_identity", lambda: ("en_core_web_sm", None))

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_changes_with_the_ner_model(monkeypatch: pytest.MonkeyPatch):
    before = _cache().feature_fingerprint()
    monkeypatch.setattr(config, "ner_model", "example/other-ner-model")

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_works_without_an_embedding_dir():
    assert not (_models_dir() / "embedding").exists()

    assert _cache().feature_fingerprint()


@pytest.fixture
def embedding_file() -> Path:
    embedding = _models_dir() / "embedding" / "sub"
    embedding.mkdir(parents=True)
    path = embedding / "model.safetensors"
    path.write_bytes(b"weights")
    os.utime(path, ns=(1_000_000_000, 1_000_000_000))
    return path


def test_feature_fingerprint_changes_when_an_embedding_file_is_added(embedding_file: Path):
    before = _cache().feature_fingerprint()
    (embedding_file.parent / "tokenizer.json").write_text("{}")

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_changes_with_an_embedding_file_size(embedding_file: Path):
    before = _cache().feature_fingerprint()
    embedding_file.write_bytes(b"more weights")
    os.utime(embedding_file, ns=(1_000_000_000, 1_000_000_000))

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_changes_with_an_embedding_file_mtime(embedding_file: Path):
    before = _cache().feature_fingerprint()
    os.utime(embedding_file, ns=(2_000_000_000, 2_000_000_000))

    assert _cache().feature_fingerprint() != before


def test_feature_fingerprint_changes_with_an_embedding_file_name(embedding_file: Path):
    before = _cache().feature_fingerprint()
    renamed = embedding_file.with_name("renamed.safetensors")
    embedding_file.rename(renamed)
    os.utime(renamed, ns=(1_000_000_000, 1_000_000_000))

    assert _cache().feature_fingerprint() != before


# --------------------------------------------------------------------------------------------------------------------
# Round trip: CachedDocument / TrainingExample survive store then load
# --------------------------------------------------------------------------------------------------------------------


def _example() -> Any:
    from lang3s.nlp.pipeline.coref.ranker import CandidatePairs
    from lang3s.training.coref.train_coref_ranker import TrainingExample

    genders = [3, 1, 1, 2]
    gen = torch.Generator().manual_seed(0)
    embs = torch.randn(len(genders), DIM, generator=gen)
    heads = torch.randn(len(genders), DIM, generator=gen)
    m_idx: list[int] = []
    c_idx: list[int] = []
    routing: dict[int, list[int]] = {}
    for i in range(1, len(genders)):
        for j in range(i):
            routing.setdefault(i, []).append(len(m_idx))
            m_idx.append(i)
            c_idx.append(j)

    def batch(idx: list[int]) -> dict[str, torch.Tensor]:
        return {
            "emb": embs[idx],
            "pos_idx": torch.full((len(idx),), 12, dtype=torch.long),
            "ner_idx": torch.full((len(idx),), 1, dtype=torch.long),
            "gender_idx": torch.tensor([genders[k] for k in idx], dtype=torch.long),
            # Story 130
            "det_idx": torch.tensor([(k % 6) + 1 for k in idx], dtype=torch.long),
            "number_idx": torch.tensor([k % 3 for k in idx], dtype=torch.long),
            "head_emb": heads[idx],
        }

    pairs = CandidatePairs(
        mention_batch=batch(m_idx),
        candidate_batch=batch(c_idx),
        distances=torch.tensor([min(i - j, 9) for i, j in zip(m_idx, c_idx)], dtype=torch.long),
        routing=routing,
    )
    golds = {1: [0], 2: [2], 3: [1, 3]}
    targets = [(torch.tensor(routing[i]), torch.tensor(gold), set(gold)) for i, gold in sorted(golds.items())]
    return TrainingExample(
        source="wikinews",
        pairs=pairs,
        targets=targets,
        gender_idx=[genders[i] for i in sorted(golds)],
        embedding_dim=DIM,
        kinds=["nominal", "entity", "nominal"],
    )


def _gold_counts(total: int, dropped: int) -> dict[str, dict[str, int]]:
    """Per-kind gold mention counts with ``total`` gold mentions, ``dropped`` of them dropped (story 129)."""
    return {
        "entity": {"aligned": total - dropped, "dropped": dropped},
        "nominal": {"aligned": 0, "dropped": 0},
        "pronoun": {"aligned": 0, "dropped": 0},
    }


def _assert_same_batch(a: dict[str, torch.Tensor], b: dict[str, torch.Tensor]) -> None:
    assert set(a) == set(b)
    for key in a:
        assert isinstance(b[key], torch.Tensor), key
        assert a[key].dtype == b[key].dtype, key
        assert torch.equal(a[key], b[key]), key


def test_store_then_load_round_trips_a_training_example(cache_dir: Path):
    fc = _cache()
    example = _example()

    cache = fc.FeatureCache(cache_dir)
    cache.store(
        "k1",
        fc.CachedDocument(
            example=example, pre_sieve_example=None, gold_total=9, dropped=2, gold_counts=_gold_counts(9, 2)
        ),
    )
    loaded = cache.load("k1")

    assert isinstance(loaded, fc.CachedDocument)
    assert loaded.gold_total == 9
    assert loaded.dropped == 2
    assert loaded.gold_counts == _gold_counts(9, 2)
    got = loaded.example
    assert got is not None
    assert got.source == "wikinews"
    assert got.kinds == ["nominal", "entity", "nominal"]
    assert got.embedding_dim == DIM
    assert got.gender_idx == example.gender_idx
    assert got.pairs.routing == example.pairs.routing
    assert all(isinstance(k, int) for k in got.pairs.routing)
    _assert_same_batch(example.pairs.mention_batch, got.pairs.mention_batch)
    _assert_same_batch(example.pairs.candidate_batch, got.pairs.candidate_batch)
    assert got.pairs.distances.dtype == example.pairs.distances.dtype
    assert torch.equal(got.pairs.distances, example.pairs.distances)
    assert len(got.targets) == len(example.targets)
    for (want_idx, want_gold, want_set), (idx, gold, gold_set) in zip(example.targets, got.targets):
        assert torch.equal(idx, want_idx)
        assert idx.dtype == want_idx.dtype
        assert torch.equal(gold, want_gold)
        assert gold.dtype == want_gold.dtype
        assert isinstance(gold_set, set)
        assert gold_set == want_set


def test_store_then_load_round_trips_a_document_without_an_example(cache_dir: Path):
    fc = _cache()
    cache = fc.FeatureCache(cache_dir)

    cache.store(
        "empty",
        fc.CachedDocument(
            example=None, pre_sieve_example=None, gold_total=3, dropped=3, gold_counts=_gold_counts(3, 3)
        ),
    )
    loaded = cache.load("empty")

    assert loaded == fc.CachedDocument(
        example=None, pre_sieve_example=None, gold_total=3, dropped=3, gold_counts=_gold_counts(3, 3)
    )


def test_store_then_load_round_trips_per_kind_gold_counts(cache_dir: Path):
    """Story 129 AC3/AC4: the per-kind aligned and dropped counts survive the cache unchanged."""
    fc = _cache()
    counts = {
        "entity": {"aligned": 4, "dropped": 1},
        "nominal": {"aligned": 2, "dropped": 3},
        "pronoun": {"aligned": 5, "dropped": 0},
    }

    fc.FeatureCache(cache_dir).store(
        "k", fc.CachedDocument(example=_example(), pre_sieve_example=None, gold_total=15, dropped=4, gold_counts=counts)
    )
    loaded = fc.FeatureCache(cache_dir).load("k")

    assert loaded is not None
    assert loaded.gold_counts == counts
    assert loaded.example is not None
    assert loaded.example.kinds == ["nominal", "entity", "nominal"]


def test_stored_entries_have_version_4(cache_dir: Path):
    fc = _cache()
    fc.FeatureCache(cache_dir).store(
        "k",
        fc.CachedDocument(
            example=_example(), pre_sieve_example=None, gold_total=1, dropped=0, gold_counts=_gold_counts(1, 0)
        ),
    )

    payload = torch.load(cache_dir / "k.pt", map_location="cpu", weights_only=True)

    assert payload["version"] == 4


def _to_version_1(payload: dict[str, Any]) -> None:
    """Rewrite a stored entry in the story 128 format: version 1, no per-kind counts, no anaphor kinds."""
    payload["version"] = 1
    payload.pop("gold_counts", None)
    if payload.get("example") is not None:
        payload["example"].pop("kinds", None)


def _to_version_2(payload: dict[str, Any]) -> None:
    """Rewrite a stored entry in the story 129 format: version 2, batches without the story 130 features."""
    payload["version"] = 2
    if payload.get("example") is not None:
        for side in ("mention_batch", "candidate_batch"):
            for key in ("det_idx", "number_idx", "head_emb"):
                payload["example"][side].pop(key, None)


def test_store_then_load_round_trips_the_story_130_features(cache_dir: Path):
    fc = _cache()
    example = _example()

    fc.FeatureCache(cache_dir).store(
        "k",
        fc.CachedDocument(
            example=example, pre_sieve_example=None, gold_total=1, dropped=0, gold_counts=_gold_counts(1, 0)
        ),
    )
    loaded = fc.FeatureCache(cache_dir).load("k")

    assert loaded is not None and loaded.example is not None
    for side in ("mention_batch", "candidate_batch"):
        got = getattr(loaded.example.pairs, side)
        want = getattr(example.pairs, side)
        assert {"det_idx", "number_idx", "head_emb"} <= set(got)
        for key in ("det_idx", "number_idx", "head_emb"):
            assert got[key].dtype == want[key].dtype, key
            assert torch.equal(got[key], want[key]), key


def test_load_discards_a_version_2_entry(cache_dir: Path, caplog: pytest.LogCaptureFixture):
    """Story 130 AC5: a story 129 entry (version 2, no determiner, number or head embedding) is never reused."""
    fc = _cache()
    caplog.set_level(logging.INFO)
    path = _store_valid(cache_dir)
    payload = torch.load(path, map_location="cpu", weights_only=True)
    _to_version_2(payload)
    torch.save(payload, path)

    assert fc.FeatureCache(cache_dir).load("k") is None
    assert not path.exists()
    assert _discard_logged(caplog)


def test_load_discards_a_version_2_entry_even_with_the_new_features(cache_dir: Path, caplog: pytest.LogCaptureFixture):
    fc = _cache()
    caplog.set_level(logging.INFO)
    path = _store_valid(cache_dir)
    payload = torch.load(path, map_location="cpu", weights_only=True)
    payload["version"] = 2
    torch.save(payload, path)

    assert fc.FeatureCache(cache_dir).load("k") is None
    assert not path.exists()


def test_run_rebuilds_every_version_2_entry(
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    warm()
    for path in _entries(cache_dir):
        payload = torch.load(path, map_location="cpu", weights_only=True)
        _to_version_2(payload)
        torch.save(payload, path)

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert set(spy.doc_ids) == ALL_DOC_IDS
    assert _cache_counts(caplog) == (0, N_DOCS)
    assert all(torch.load(p, map_location="cpu", weights_only=True)["version"] == 4 for p in _entries(cache_dir))


def test_load_discards_an_entry_in_the_old_format(cache_dir: Path, caplog: pytest.LogCaptureFixture):
    """Story 129 AC4: a version-1 entry is never reused."""
    fc = _cache()
    caplog.set_level(logging.INFO)
    path = _store_valid(cache_dir)
    payload = torch.load(path, map_location="cpu", weights_only=True)
    _to_version_1(payload)
    torch.save(payload, path)

    assert fc.FeatureCache(cache_dir).load("k") is None
    assert not path.exists()
    assert _discard_logged(caplog)


def test_load_discards_a_version_1_entry_even_with_new_fields(cache_dir: Path, caplog: pytest.LogCaptureFixture):
    fc = _cache()
    caplog.set_level(logging.INFO)
    path = _store_valid(cache_dir)
    payload = torch.load(path, map_location="cpu", weights_only=True)
    payload["version"] = 1
    torch.save(payload, path)

    assert fc.FeatureCache(cache_dir).load("k") is None
    assert not path.exists()


def test_run_rebuilds_every_entry_in_the_old_format(
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    warm()
    for path in _entries(cache_dir):
        payload = torch.load(path, map_location="cpu", weights_only=True)
        _to_version_1(payload)
        torch.save(payload, path)

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert set(spy.doc_ids) == ALL_DOC_IDS
    assert _cache_counts(caplog) == (0, N_DOCS)
    assert all(torch.load(p, map_location="cpu", weights_only=True)["version"] == 4 for p in _entries(cache_dir))


def test_load_of_a_missing_key_is_a_miss(cache_dir: Path):
    assert _cache().FeatureCache(cache_dir).load("absent") is None


def test_stored_entry_is_plain_data_loadable_with_weights_only(cache_dir: Path):
    fc = _cache()
    fc.FeatureCache(cache_dir).store(
        "k",
        fc.CachedDocument(
            example=_example(), pre_sieve_example=None, gold_total=1, dropped=0, gold_counts=_gold_counts(1, 0)
        ),
    )

    torch.load(cache_dir / "k.pt", map_location="cpu", weights_only=True)


# --------------------------------------------------------------------------------------------------------------------
# AC3: atomic writes and safe loads
# --------------------------------------------------------------------------------------------------------------------


def test_store_creates_the_directory(tmp_path: Path):
    fc = _cache()
    directory = tmp_path / "a" / "b" / "cache"

    fc.FeatureCache(directory).store(
        "k",
        fc.CachedDocument(
            example=None, pre_sieve_example=None, gold_total=0, dropped=0, gold_counts=_gold_counts(0, 0)
        ),
    )

    assert (directory / "k.pt").is_file()


def test_store_writes_a_same_directory_temp_file_then_replaces(monkeypatch: pytest.MonkeyPatch, cache_dir: Path):
    fc = _cache()
    calls: list[tuple[Path, Path]] = []
    real_replace = os.replace

    def spy(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        calls.append((Path(src), Path(dst)))
        assert Path(src).is_file(), "os.replace was called before the temp file was written"
        real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", spy)

    fc.FeatureCache(cache_dir).store(
        "k",
        fc.CachedDocument(
            example=_example(), pre_sieve_example=None, gold_total=4, dropped=1, gold_counts=_gold_counts(4, 1)
        ),
    )

    assert len(calls) == 1
    src, dst = calls[0]
    assert dst.resolve() == (cache_dir / "k.pt").resolve()
    assert src.resolve().parent == cache_dir.resolve()
    assert src.resolve() != dst.resolve()
    assert sorted(p.name for p in cache_dir.iterdir()) == ["k.pt"]


def test_failed_store_leaves_no_temp_file(monkeypatch: pytest.MonkeyPatch, cache_dir: Path):
    fc = _cache()

    def bad_save(obj: Any, f: Any, *args: Any, **kwargs: Any) -> None:
        if isinstance(f, (str, os.PathLike)):
            Path(f).write_bytes(b"partial")
        else:
            f.write(b"partial")
        raise RuntimeError("disk full")

    monkeypatch.setattr(torch, "save", bad_save)

    try:
        fc.FeatureCache(cache_dir).store(
            "k",
            fc.CachedDocument(
                example=None, pre_sieve_example=None, gold_total=0, dropped=0, gold_counts=_gold_counts(0, 0)
            ),
        )
    except RuntimeError:
        pass

    leftovers = [p.name for p in cache_dir.iterdir()] if cache_dir.exists() else []
    assert leftovers == []


def test_load_uses_weights_only(monkeypatch: pytest.MonkeyPatch, cache_dir: Path):
    fc = _cache()
    cache = fc.FeatureCache(cache_dir)
    cache.store(
        "k",
        fc.CachedDocument(
            example=_example(), pre_sieve_example=None, gold_total=1, dropped=0, gold_counts=_gold_counts(1, 0)
        ),
    )
    calls: list[dict[str, Any]] = []
    real_load = torch.load

    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return real_load(*args, **kwargs)

    monkeypatch.setattr(torch, "load", spy)

    assert cache.load("k") is not None
    assert calls
    assert all(kw.get("weights_only") is True for kw in calls)


def _write_corrupt(path: Path, kind: str) -> None:
    if kind == "garbage":
        path.write_bytes(b"this is not a torch file")
    elif kind == "truncated":
        data = path.read_bytes()
        path.write_bytes(data[: len(data) // 2])
    elif kind == "empty":
        path.write_bytes(b"")
    elif kind == "wrong-shape-dict":
        torch.save({"x": 1}, path)
    elif kind == "wrong-shape-list":
        torch.save([1, 2, 3], path)
    elif kind == "wrong-shape-tensor":
        torch.save(torch.zeros(3), path)
    elif kind == "unsafe-pickle":
        torch.save({"payload": argparse.Namespace(a=1)}, path)
    else:
        raise AssertionError(kind)


CORRUPT_KINDS = [
    "garbage",
    "truncated",
    "empty",
    "wrong-shape-dict",
    "wrong-shape-list",
    "wrong-shape-tensor",
    "unsafe-pickle",
]


@pytest.mark.parametrize("kind", CORRUPT_KINDS)
def test_load_discards_an_unreadable_entry(kind: str, cache_dir: Path, caplog: pytest.LogCaptureFixture):
    fc = _cache()
    caplog.set_level(logging.INFO)
    cache = fc.FeatureCache(cache_dir)
    cache.store(
        "k",
        fc.CachedDocument(
            example=_example(), pre_sieve_example=None, gold_total=1, dropped=0, gold_counts=_gold_counts(1, 0)
        ),
    )
    _write_corrupt(cache_dir / "k.pt", kind)

    assert cache.load("k") is None
    assert not (cache_dir / "k.pt").exists()
    assert _discard_logged(caplog)


@pytest.mark.parametrize("kind", ["garbage", "truncated", "wrong-shape-dict"])
def test_run_rebuilds_a_corrupt_entry(
    kind: str,
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    warm()
    victim = _entries(cache_dir)[0]
    _write_corrupt(victim, kind)

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert len(spy.doc_ids) == 1
    assert _cache_counts(caplog) == (N_DOCS - 1, 1)
    assert _discard_logged(caplog)
    assert _cache().FeatureCache(cache_dir).load(victim.stem) is not None


# --------------------------------------------------------------------------------------------------------------------
# AC3: a well-formed envelope holding malformed nested data is discarded too
#
# Each mutation loads a valid stored entry with ``torch.load(weights_only=True)``, breaks one nested field, and saves
# it back. Every mutation either crashes training (``FastCorefRanker.batch_predict`` or the loss) or yields a
# semantically invalid example, so ``FeatureCache.load`` must treat it as corrupt.
# --------------------------------------------------------------------------------------------------------------------


def _store_valid(cache_dir: Path, key: str = "k") -> Path:
    fc = _cache()
    fc.FeatureCache(cache_dir).store(
        key,
        fc.CachedDocument(
            example=_example(), pre_sieve_example=None, gold_total=9, dropped=2, gold_counts=_gold_counts(9, 2)
        ),
    )
    return cache_dir / f"{key}.pt"


def _n_pairs(payload: dict[str, Any]) -> int:
    return int(payload["example"]["distances"].shape[0])


def _mutate_entry(path: Path, mutate: Callable[[dict[str, Any]], None]) -> None:
    payload = torch.load(path, map_location="cpu", weights_only=True)
    assert payload["example"] is not None, "the victim entry must hold a training example"
    mutate(payload)
    torch.save(payload, path)


def _mb(p: dict[str, Any]) -> dict[str, torch.Tensor]:
    return p["example"]["mention_batch"]


def _cb(p: dict[str, Any]) -> dict[str, torch.Tensor]:
    return p["example"]["candidate_batch"]


def _set_target(p: dict[str, Any], slot: int, value: Any) -> None:
    """Replace one slot (0 indices, 1 gold, 2 gold set) of the first target."""
    target = list(p["example"]["targets"][0])
    target[slot] = value
    p["example"]["targets"][0] = target


def _m_emb_1d(p: dict[str, Any]) -> None:
    _mb(p)["emb"] = torch.zeros(_n_pairs(p))


def _m_emb_wrong_dim(p: dict[str, Any]) -> None:
    _mb(p)["emb"] = torch.zeros(_n_pairs(p), DIM + 1)


def _c_emb_wrong_dim(p: dict[str, Any]) -> None:
    _cb(p)["emb"] = torch.zeros(_n_pairs(p), DIM - 1)


def _emb_integer_dtype(p: dict[str, Any]) -> None:
    _mb(p)["emb"] = _mb(p)["emb"].long()


def _candidate_rows_mismatch(p: dict[str, Any]) -> None:
    """The candidate batch is internally consistent but has one row fewer than the mention batch."""
    batch = _cb(p)
    for key in list(batch):
        batch[key] = batch[key][:-1]


def _row_mismatch_within_batch(p: dict[str, Any]) -> None:
    _mb(p)["pos_idx"] = _mb(p)["pos_idx"][:-1]


def _missing_feature_key(p: dict[str, Any]) -> None:
    del _mb(p)["ner_idx"]


def _missing_candidate_emb(p: dict[str, Any]) -> None:
    del _cb(p)["emb"]


def _extra_feature_key(p: dict[str, Any]) -> None:
    _cb(p)["extra"] = torch.zeros(_n_pairs(p), dtype=torch.long)


def _metadata_float(p: dict[str, Any]) -> None:
    _mb(p)["gender_idx"] = _mb(p)["gender_idx"].float()


def _metadata_2d(p: dict[str, Any]) -> None:
    _cb(p)["pos_idx"] = _cb(p)["pos_idx"].unsqueeze(1)


def _metadata_negative(p: dict[str, Any]) -> None:
    _mb(p)["ner_idx"] = torch.full((_n_pairs(p),), -1, dtype=torch.long)


def _head_emb_1d(p: dict[str, Any]) -> None:
    _mb(p)["head_emb"] = torch.zeros(_n_pairs(p))


def _head_emb_wrong_dim(p: dict[str, Any]) -> None:
    _cb(p)["head_emb"] = torch.zeros(_n_pairs(p), DIM + 1)


def _head_emb_integer_dtype(p: dict[str, Any]) -> None:
    _mb(p)["head_emb"] = _mb(p)["head_emb"].long()


def _head_emb_rows_mismatch(p: dict[str, Any]) -> None:
    _cb(p)["head_emb"] = _cb(p)["head_emb"][:-1]


def _missing_head_emb(p: dict[str, Any]) -> None:
    del _cb(p)["head_emb"]


def _missing_det_idx(p: dict[str, Any]) -> None:
    del _mb(p)["det_idx"]


def _missing_number_idx(p: dict[str, Any]) -> None:
    del _cb(p)["number_idx"]


def _det_idx_float(p: dict[str, Any]) -> None:
    _mb(p)["det_idx"] = _mb(p)["det_idx"].float()


def _number_idx_negative(p: dict[str, Any]) -> None:
    _cb(p)["number_idx"] = torch.full((_n_pairs(p),), -1, dtype=torch.long)


def _det_idx_rows_mismatch(p: dict[str, Any]) -> None:
    _mb(p)["det_idx"] = _mb(p)["det_idx"][:-1]


def _distances_float(p: dict[str, Any]) -> None:
    p["example"]["distances"] = p["example"]["distances"].float()


def _distances_2d(p: dict[str, Any]) -> None:
    p["example"]["distances"] = p["example"]["distances"].unsqueeze(1)


def _distances_wrong_length(p: dict[str, Any]) -> None:
    p["example"]["distances"] = p["example"]["distances"][:-1]


def _distances_negative(p: dict[str, Any]) -> None:
    p["example"]["distances"] = torch.full((_n_pairs(p),), -1, dtype=torch.long)


def _target_indices_2d(p: dict[str, Any]) -> None:
    _set_target(p, 0, p["example"]["targets"][0][0].unsqueeze(0))


def _target_indices_float(p: dict[str, Any]) -> None:
    _set_target(p, 0, p["example"]["targets"][0][0].float())


def _target_index_out_of_range(p: dict[str, Any]) -> None:
    _set_target(p, 0, torch.tensor([_n_pairs(p)]))


def _target_gold_float(p: dict[str, Any]) -> None:
    _set_target(p, 1, p["example"]["targets"][0][1].float())


def _target_gold_2d(p: dict[str, Any]) -> None:
    _set_target(p, 1, p["example"]["targets"][0][1].unsqueeze(0))


def _target_gold_out_of_range(p: dict[str, Any]) -> None:
    """Gold positions index ``[dummy, *scores[indices]]``, so ``len(indices) + 1`` is out of range."""
    indices = p["example"]["targets"][0][0]
    beyond = int(indices.shape[0]) + 1
    p["example"]["targets"][0] = [indices, torch.tensor([beyond]), [beyond]]


def _target_gold_negative(p: dict[str, Any]) -> None:
    indices = p["example"]["targets"][0][0]
    p["example"]["targets"][0] = [indices, torch.tensor([-1]), [-1]]


def _target_gold_empty(p: dict[str, Any]) -> None:
    indices = p["example"]["targets"][0][0]
    p["example"]["targets"][0] = [indices, torch.tensor([], dtype=torch.long), []]


def _target_gold_set_disagrees(p: dict[str, Any]) -> None:
    _set_target(p, 2, [int(g) + 1 for g in p["example"]["targets"][0][2]])


def _routing_index_out_of_range(p: dict[str, Any]) -> None:
    mention, indices = p["example"]["routing"][0]
    p["example"]["routing"][0] = [mention, [*indices[:-1], _n_pairs(p)]]


def _routing_index_negative(p: dict[str, Any]) -> None:
    mention, indices = p["example"]["routing"][0]
    p["example"]["routing"][0] = [mention, [-1, *indices[1:]]]


def _gender_idx_longer_than_targets(p: dict[str, Any]) -> None:
    p["example"]["gender_idx"] = [*p["example"]["gender_idx"], 1]


def _targets_fewer_than_routing(p: dict[str, Any]) -> None:
    p["example"]["targets"] = p["example"]["targets"][:-1]
    p["example"]["gender_idx"] = p["example"]["gender_idx"][:-1]


def _routing_fewer_than_targets(p: dict[str, Any]) -> None:
    p["example"]["routing"] = p["example"]["routing"][:-1]


def _embedding_dim_mismatch(p: dict[str, Any]) -> None:
    p["example"]["embedding_dim"] = DIM * 2


def _embedding_dim_zero(p: dict[str, Any]) -> None:
    p["example"]["embedding_dim"] = 0


def _gold_total_negative(p: dict[str, Any]) -> None:
    p["gold_total"] = -1


def _dropped_negative(p: dict[str, Any]) -> None:
    p["dropped"] = -1


def _dropped_exceeds_gold_total(p: dict[str, Any]) -> None:
    p["dropped"] = p["gold_total"] + 1


def _kinds_longer_than_targets(p: dict[str, Any]) -> None:
    p["example"]["kinds"].append("entity")


def _kinds_missing(p: dict[str, Any]) -> None:
    del p["example"]["kinds"]


def _kind_unknown(p: dict[str, Any]) -> None:
    p["example"]["kinds"][0] = "banana"


def _gold_counts_missing(p: dict[str, Any]) -> None:
    del p["gold_counts"]


def _gold_counts_not_a_dict(p: dict[str, Any]) -> None:
    p["gold_counts"] = [1, 2]


def _gold_count_negative(p: dict[str, Any]) -> None:
    p["gold_counts"]["entity"]["aligned"] = -1


def _gold_count_not_an_int(p: dict[str, Any]) -> None:
    p["gold_counts"]["nominal"]["dropped"] = 1.5


NESTED_MUTATIONS: dict[str, Callable[[dict[str, Any]], None]] = {
    "mention-emb-1d": _m_emb_1d,
    "mention-emb-wrong-dim": _m_emb_wrong_dim,
    "candidate-emb-wrong-dim": _c_emb_wrong_dim,
    "emb-integer-dtype": _emb_integer_dtype,
    "candidate-rows-mismatch": _candidate_rows_mismatch,
    "row-mismatch-within-batch": _row_mismatch_within_batch,
    "missing-feature-key": _missing_feature_key,
    "missing-candidate-emb": _missing_candidate_emb,
    "extra-feature-key": _extra_feature_key,
    "metadata-float": _metadata_float,
    "metadata-2d": _metadata_2d,
    "metadata-negative": _metadata_negative,
    "head-emb-1d": _head_emb_1d,
    "head-emb-wrong-dim": _head_emb_wrong_dim,
    "head-emb-integer-dtype": _head_emb_integer_dtype,
    "head-emb-rows-mismatch": _head_emb_rows_mismatch,
    "missing-head-emb": _missing_head_emb,
    "missing-det-idx": _missing_det_idx,
    "missing-number-idx": _missing_number_idx,
    "det-idx-float": _det_idx_float,
    "number-idx-negative": _number_idx_negative,
    "det-idx-rows-mismatch": _det_idx_rows_mismatch,
    "distances-float": _distances_float,
    "distances-2d": _distances_2d,
    "distances-wrong-length": _distances_wrong_length,
    "distances-negative": _distances_negative,
    "target-indices-2d": _target_indices_2d,
    "target-indices-float": _target_indices_float,
    "target-index-out-of-range": _target_index_out_of_range,
    "target-gold-float": _target_gold_float,
    "target-gold-2d": _target_gold_2d,
    "target-gold-out-of-range": _target_gold_out_of_range,
    "target-gold-negative": _target_gold_negative,
    "target-gold-empty": _target_gold_empty,
    "target-gold-set-disagrees": _target_gold_set_disagrees,
    "routing-index-out-of-range": _routing_index_out_of_range,
    "routing-index-negative": _routing_index_negative,
    "gender-idx-longer-than-targets": _gender_idx_longer_than_targets,
    "targets-fewer-than-routing": _targets_fewer_than_routing,
    "routing-fewer-than-targets": _routing_fewer_than_targets,
    "embedding-dim-mismatch": _embedding_dim_mismatch,
    "embedding-dim-zero": _embedding_dim_zero,
    "gold-total-negative": _gold_total_negative,
    "dropped-negative": _dropped_negative,
    "dropped-exceeds-gold-total": _dropped_exceeds_gold_total,
    "kinds-longer-than-targets": _kinds_longer_than_targets,
    "kinds-missing": _kinds_missing,
    "kind-unknown": _kind_unknown,
    "gold-counts-missing": _gold_counts_missing,
    "gold-counts-not-a-dict": _gold_counts_not_a_dict,
    "gold-count-negative": _gold_count_negative,
    "gold-count-not-an-int": _gold_count_not_an_int,
}


@pytest.mark.parametrize("name", list(NESTED_MUTATIONS))
def test_load_discards_an_entry_with_malformed_nested_data(
    name: str, cache_dir: Path, caplog: pytest.LogCaptureFixture
):
    fc = _cache()
    caplog.set_level(logging.INFO)
    path = _store_valid(cache_dir)
    _mutate_entry(path, NESTED_MUTATIONS[name])

    assert fc.FeatureCache(cache_dir).load("k") is None
    assert not path.exists()
    assert _discard_logged(caplog)


def _first_entry_with_an_example(directory: Path) -> Path:
    for path in _entries(directory):
        if torch.load(path, map_location="cpu", weights_only=True)["example"] is not None:
            return path
    raise AssertionError("no cached entry holds a training example")


def test_run_rebuilds_an_entry_with_a_one_dimensional_embedding(
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    warm()
    victim = _first_entry_with_an_example(cache_dir)
    _mutate_entry(victim, _m_emb_1d)

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert _discard_logged(caplog)
    assert _cache_counts(caplog) == (N_DOCS - 1, 1)
    assert len(spy.doc_ids) == 1
    rebuilt = _cache().FeatureCache(cache_dir).load(victim.stem)
    assert rebuilt is not None
    assert rebuilt.example is not None
    assert rebuilt.example.pairs.mention_batch["emb"].dim() == 2
    assert _metrics(tmp_path / "rerun" / "coref.pt") == _metrics(tmp_path / "warm" / "coref.pt")


# --------------------------------------------------------------------------------------------------------------------
# AC4: --no-cache neither reads nor writes
# --------------------------------------------------------------------------------------------------------------------


def test_no_cache_does_not_create_the_cache_dir(pipeline: Any, inputs: list[Path], cache_dir: Path, tmp_path: Path):
    output = tmp_path / "out" / "coref.pt"

    assert _run(inputs, output, "--cache-dir", str(cache_dir), "--no-cache", pipeline=pipeline) == 0

    assert not cache_dir.exists()
    assert output.exists()


def test_no_cache_does_not_create_the_default_cache_dir(pipeline: Any, inputs: list[Path], tmp_path: Path):
    assert _run(inputs, tmp_path / "out" / "coref.pt", "--no-cache", pipeline=pipeline) == 0

    assert not (config.root_dir / "cache" / "coref_features").exists()


def test_no_cache_writes_nothing_to_an_existing_cache_dir(
    pipeline: Any, inputs: list[Path], cache_dir: Path, tmp_path: Path
):
    cache_dir.mkdir()

    assert (
        _run(inputs, tmp_path / "out" / "coref.pt", "--cache-dir", str(cache_dir), "--no-cache", pipeline=pipeline) == 0
    )

    assert list(cache_dir.iterdir()) == []


def test_no_cache_does_not_read_a_populated_cache(
    warm: Callable[[], None], pipeline: Any, inputs: list[Path], cache_dir: Path, tmp_path: Path
):
    warm()
    before = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in cache_dir.iterdir()}
    spy = SpyPipeline(pipeline)

    output = tmp_path / "nocache" / "coref.pt"
    assert _run(inputs, output, "--cache-dir", str(cache_dir), "--no-cache", pipeline=spy) == 0

    assert set(spy.doc_ids) == ALL_DOC_IDS
    assert len(spy.doc_ids) == N_DOCS
    assert {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in cache_dir.iterdir()} == before


# --------------------------------------------------------------------------------------------------------------------
# AC4 / AC5: cached and uncached runs give identical results
# --------------------------------------------------------------------------------------------------------------------


def test_cached_and_uncached_runs_write_identical_metrics_and_checkpoints(
    pipeline: Any, inputs: list[Path], cache_dir: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.INFO)
    a = tmp_path / "a" / "coref.pt"
    b = tmp_path / "b" / "coref.pt"
    c = tmp_path / "c" / "coref.pt"

    assert _run(inputs, a, "--cache-dir", str(cache_dir), "--no-cache", pipeline=pipeline, seed=3) == 0
    dropped_a = _dropped_line(caplog)
    caplog.clear()
    assert _run(inputs, b, "--cache-dir", str(cache_dir), pipeline=pipeline, seed=3) == 0
    dropped_b = _dropped_line(caplog)
    caplog.clear()
    assert _run(inputs, c, "--cache-dir", str(cache_dir), pipeline=ExplodingPipeline(), seed=3) == 0
    dropped_c = _dropped_line(caplog)

    assert _cache_counts(caplog) == (N_DOCS, 0)
    assert dropped_a == dropped_b == dropped_c
    assert _metrics(a) == _metrics(b) == _metrics(c)
    _assert_same_state(_state_dict(a), _state_dict(c))
    _assert_same_state(_state_dict(a), _state_dict(b))


def test_cached_run_with_another_seed_matches_an_uncached_run_with_that_seed(
    warm: Callable[[], None], pipeline: Any, inputs: list[Path], cache_dir: Path, tmp_path: Path
):
    """The cache holds features only: a warm cache built with seed 7 serves a seed-21 run unchanged."""
    warm()
    uncached = tmp_path / "uncached" / "coref.pt"
    cached = tmp_path / "cached" / "coref.pt"

    assert _run(inputs, uncached, "--no-cache", pipeline=pipeline, seed=21) == 0
    assert _run(inputs, cached, "--cache-dir", str(cache_dir), pipeline=ExplodingPipeline(), seed=21) == 0

    assert _metrics(uncached) == _metrics(cached)
    _assert_same_state(_state_dict(uncached), _state_dict(cached))


# --------------------------------------------------------------------------------------------------------------------
# AC6: README
# --------------------------------------------------------------------------------------------------------------------


def _cache_sections(readme: str) -> str:
    """The README sections (split on Markdown headings) that mention ``--cache-dir`` or ``--no-cache``."""
    sections = re.split(r"(?m)^(?=#)", readme)
    return "\n".join(s for s in sections if "--cache-dir" in s or "--no-cache" in s)


def test_training_readme_documents_the_feature_cache():
    readme = TRAINING_README.read_text(encoding="utf-8")
    text = _cache_sections(readme)

    assert "--cache-dir" in text
    assert "--no-cache" in text
    assert "root_dir" in text
    assert "coref_features" in text


@pytest.mark.parametrize(
    "terms",
    [
        ("lang3s.nlp.pipeline.coref",),
        ("gender",),
        ("spaCy", "spacy"),
        ("ner_model", "NER_MODEL"),
        ("embedding",),
        ("cluster",),
    ],
    ids=["coref-source", "gender-data", "spacy-model", "ner-model", "embedding-files", "document-clusters"],
)
def test_training_readme_lists_what_invalidates_the_cache(terms: tuple[str, ...]):
    text = _cache_sections(TRAINING_README.read_text(encoding="utf-8"))

    assert any(term in text for term in terms), terms


# --------------------------------------------------------------------------------------------------------------------
# Story 142 (AC1, AC5): entries hold the pre-sieve example too, and are version 4
# --------------------------------------------------------------------------------------------------------------------
# Interface under test (approved design): ``CachedDocument(example, pre_sieve_example, gold_total, dropped,
# gold_counts)``; ``example`` is the post-sieve example and ``pre_sieve_example`` the pre-sieve one (either may be
# ``None``). The encoded entry is version 4; a version-3 entry (no pre-sieve example) is discarded and rebuilt, and a
# malformed pre-sieve example is rejected like a malformed post-sieve one.


def _pre_sieve_example() -> Any:
    """A training example distinguishable from ``_example()`` by its source and kinds."""
    example = _example()
    example.source = "ontogum"
    example.kinds = ["entity", "entity", "nominal"]
    return example


def _assert_same_example(got: Any, want: Any) -> None:
    assert got is not None
    assert got.source == want.source
    assert got.kinds == want.kinds
    assert got.embedding_dim == want.embedding_dim
    assert got.gender_idx == want.gender_idx
    assert got.pairs.routing == want.pairs.routing
    _assert_same_batch(want.pairs.mention_batch, got.pairs.mention_batch)
    _assert_same_batch(want.pairs.candidate_batch, got.pairs.candidate_batch)
    assert torch.equal(got.pairs.distances, want.pairs.distances)
    assert len(got.targets) == len(want.targets)
    for (want_idx, want_gold, want_set), (idx, gold, gold_set) in zip(want.targets, got.targets):
        assert torch.equal(idx, want_idx)
        assert torch.equal(gold, want_gold)
        assert gold_set == want_set


def test_cached_document_has_a_pre_sieve_example_after_the_post_sieve_example():
    from dataclasses import fields

    names = [field.name for field in fields(_cache().CachedDocument)]

    assert names[:2] == ["example", "pre_sieve_example"]
    assert set(names) == {"example", "pre_sieve_example", "gold_total", "dropped", "gold_counts"}


def test_store_then_load_round_trips_both_examples(cache_dir: Path):
    fc = _cache()
    post, pre = _example(), _pre_sieve_example()

    fc.FeatureCache(cache_dir).store(
        "k",
        fc.CachedDocument(example=post, pre_sieve_example=pre, gold_total=9, dropped=2, gold_counts=_gold_counts(9, 2)),
    )
    loaded = fc.FeatureCache(cache_dir).load("k")

    assert loaded is not None
    _assert_same_example(loaded.example, post)
    _assert_same_example(loaded.pre_sieve_example, pre)
    assert loaded.gold_total == 9 and loaded.dropped == 2


def test_store_then_load_round_trips_a_pre_sieve_example_without_a_post_sieve_example(cache_dir: Path):
    """A document the sieves fully resolve has pre-sieve anaphors only."""
    fc = _cache()
    pre = _pre_sieve_example()

    fc.FeatureCache(cache_dir).store(
        "k",
        fc.CachedDocument(example=None, pre_sieve_example=pre, gold_total=4, dropped=0, gold_counts=_gold_counts(4, 0)),
    )
    loaded = fc.FeatureCache(cache_dir).load("k")

    assert loaded is not None
    assert loaded.example is None
    _assert_same_example(loaded.pre_sieve_example, pre)


def test_store_then_load_round_trips_a_post_sieve_example_without_a_pre_sieve_example(cache_dir: Path):
    fc = _cache()
    post = _example()

    fc.FeatureCache(cache_dir).store(
        "k",
        fc.CachedDocument(
            example=post, pre_sieve_example=None, gold_total=1, dropped=0, gold_counts=_gold_counts(1, 0)
        ),
    )
    loaded = fc.FeatureCache(cache_dir).load("k")

    assert loaded is not None
    assert loaded.pre_sieve_example is None
    _assert_same_example(loaded.example, post)


def _store_with_pre_sieve(cache_dir: Path, key: str = "k") -> Path:
    fc = _cache()
    fc.FeatureCache(cache_dir).store(
        key,
        fc.CachedDocument(
            example=_example(),
            pre_sieve_example=_pre_sieve_example(),
            gold_total=9,
            dropped=2,
            gold_counts=_gold_counts(9, 2),
        ),
    )
    return cache_dir / f"{key}.pt"


def _to_version_3(payload: dict[str, Any]) -> None:
    """Rewrite a stored entry in the story 141 format: version 3, post-sieve example only."""
    payload["version"] = 3
    payload.pop("pre_sieve_example", None)


def test_load_discards_a_version_3_entry(cache_dir: Path, caplog: pytest.LogCaptureFixture):
    """AC5: a cached post-sieve-only entry is never reused."""
    fc = _cache()
    caplog.set_level(logging.INFO)
    path = _store_with_pre_sieve(cache_dir)
    payload = torch.load(path, map_location="cpu", weights_only=True)
    _to_version_3(payload)
    torch.save(payload, path)

    assert fc.FeatureCache(cache_dir).load("k") is None
    assert not path.exists()
    assert _discard_logged(caplog)


def test_load_discards_a_version_3_entry_even_with_a_pre_sieve_example(cache_dir: Path):
    fc = _cache()
    path = _store_with_pre_sieve(cache_dir)
    payload = torch.load(path, map_location="cpu", weights_only=True)
    payload["version"] = 3
    torch.save(payload, path)

    assert fc.FeatureCache(cache_dir).load("k") is None
    assert not path.exists()


def test_load_discards_a_version_4_entry_without_the_pre_sieve_example_key(cache_dir: Path):
    fc = _cache()
    path = _store_with_pre_sieve(cache_dir)
    payload = torch.load(path, map_location="cpu", weights_only=True)
    assert payload["version"] == 4
    payload.pop("pre_sieve_example")
    torch.save(payload, path)

    assert fc.FeatureCache(cache_dir).load("k") is None
    assert not path.exists()


def _pre_emb_1d(p: dict[str, Any]) -> None:
    p["pre_sieve_example"]["mention_batch"]["emb"] = p["pre_sieve_example"]["mention_batch"]["emb"][:, 0].contiguous()


def _pre_kind_unknown(p: dict[str, Any]) -> None:
    p["pre_sieve_example"]["kinds"][0] = "pronoun"


def _pre_target_out_of_range(p: dict[str, Any]) -> None:
    target = list(p["pre_sieve_example"]["targets"][0])
    target[0] = torch.tensor([int(p["pre_sieve_example"]["distances"].shape[0])])
    p["pre_sieve_example"]["targets"][0] = target


def _pre_not_a_dict(p: dict[str, Any]) -> None:
    p["pre_sieve_example"] = [1, 2, 3]


@pytest.mark.parametrize(
    "mutate",
    [_pre_emb_1d, _pre_kind_unknown, _pre_target_out_of_range, _pre_not_a_dict],
    ids=["emb-1d", "kind-unknown", "target-out-of-range", "not-a-dict"],
)
def test_load_discards_an_entry_with_a_malformed_pre_sieve_example(
    mutate: Callable[[dict[str, Any]], None], cache_dir: Path, caplog: pytest.LogCaptureFixture
):
    fc = _cache()
    caplog.set_level(logging.INFO)
    path = _store_with_pre_sieve(cache_dir)
    payload = torch.load(path, map_location="cpu", weights_only=True)
    assert payload["pre_sieve_example"] is not None
    mutate(payload)
    torch.save(payload, path)

    assert fc.FeatureCache(cache_dir).load("k") is None
    assert not path.exists()
    assert _discard_logged(caplog)


def test_run_caches_pre_sieve_examples(warm: Callable[[], None], cache_dir: Path):
    warm()

    loaded = [_cache().FeatureCache(cache_dir).load(path.stem) for path in _entries(cache_dir)]

    assert all(entry is not None for entry in loaded)
    assert any(entry is not None and entry.pre_sieve_example is not None for entry in loaded)


def test_run_rebuilds_every_version_3_entry(
    warm: Callable[[], None],
    pipeline: Any,
    inputs: list[Path],
    cache_dir: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    warm()
    for path in _entries(cache_dir):
        payload = torch.load(path, map_location="cpu", weights_only=True)
        _to_version_3(payload)
        torch.save(payload, path)

    spy = _rerun(pipeline, inputs, cache_dir, tmp_path, caplog)

    assert set(spy.doc_ids) == ALL_DOC_IDS
    assert _cache_counts(caplog) == (0, N_DOCS)
    payloads = [torch.load(p, map_location="cpu", weights_only=True) for p in _entries(cache_dir)]
    assert all(payload["version"] == 4 for payload in payloads)
    assert any(payload.get("pre_sieve_example") is not None for payload in payloads)
    assert _metrics(tmp_path / "rerun" / "coref.pt") == _metrics(tmp_path / "warm" / "coref.pt")
