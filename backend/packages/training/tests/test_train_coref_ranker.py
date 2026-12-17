"""Story 125 (AC2, AC4, AC5, AC6): ``python -m lang3s.training.coref.train_coref_ranker``.

The trainer reads coreference corpora, runs the real ``lang3s.nlp`` pipeline (spaCy tokenization, embedding, NER),
aligns gold mentions to inference-eligible NER entities by head token, builds features with the inference
``create_coref_mention`` and candidate pairs with ``build_candidate_pairs``, trains ``FastCorefRanker`` on CPU, and
writes ``coref.pt`` (atomically) plus ``coref.pt.metrics.json``.

Offline: the Embedder is a deterministic fake (dimension 8), NER is a fake pipeline step that tags a fixed set of
names, the gender lexicon is the bundled one (``config.root_dir`` points at ``tmp_path``, so no models-dir override is
read), and spaCy tokenization uses the locked ``en_core_web_sm`` workspace dependency. No model is downloaded and no
GPU is used. The module under test is imported in each test, so its absence fails the tests here without breaking
collection elsewhere.
"""

from __future__ import annotations

import json
import logging
import math
import os
import random
import re
import runpy
import subprocess
import sys
import zlib
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import torch

from lang3s.core import config
from lang3s.nlp.embedding import EmbeddingResult, SentenceTokenMapping
from lang3s.nlp.pipeline.coref import get_gender_lexicon
from lang3s.nlp.pipeline.typedefs import PipelineDocument
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, TextAnnotation

MODULE = "lang3s.training.coref.train_coref_ranker"
DIM = 8
CHECKPOINT_KEYS = {"embedding_dim", "hidden_dim", "max_distance_bins", "model_state_dict"}
TRAINING_README = Path(__file__).resolve().parents[1] / "README.md"
REPO_ROOT = Path(__file__).resolve().parents[4]


def _trainer() -> Any:
    import lang3s.training.coref.train_coref_ranker as trainer

    return trainer


def _corpora() -> Any:
    import lang3s.training.coref.coref_corpora as corpora

    return corpora


# --------------------------------------------------------------------------------------------------------------------
# Fakes: embedder, NER step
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
    """Tag known first names as Person, known places as GPE, and person pronouns as Person (like the heuristic)."""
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


class _Explodes:
    def __init__(self, *_: Any, **__: Any) -> None:
        raise AssertionError("a model was loaded before the inputs were validated")

    def __call__(self, *_: Any, **__: Any) -> Any:
        raise AssertionError("the pipeline ran before the inputs were validated")


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Every test: deterministic fake embedder and only the bundled gender lexicon.

    ``config.root_dir`` (and so ``config.models_dir``) points under ``tmp_path``, so no ``gender_data`` override on
    the developer's machine is read. The shared lexicon cache is cleared before and after, so each test loads it
    against its own empty models dir.
    """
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


@pytest.fixture
def corpus_dir(tmp_path: Path) -> Path:
    data = tmp_path / "corpus"
    data.mkdir()
    (data / "news.jsonl").write_text("".join(json.dumps(_jsonl_record(a, b)) + "\n" for a, b in PAIRS))
    (data / "GUM_fixture.conll").write_text(ONTOGUM)
    return data


@pytest.fixture
def inputs(corpus_dir: Path) -> list[Path]:
    return [corpus_dir / "news.jsonl", corpus_dir / "GUM_fixture.conll"]


def _args(inputs: Sequence[Path], output: Path, *extra: str) -> list[str]:
    argv: list[str] = []
    for path in inputs:
        argv += ["--input", str(path)]
    return [*argv, "--output", str(output), *extra]


@pytest.fixture
def train(pipeline: Any, inputs: list[Path]) -> Callable[..., Path]:
    """Run ``main`` on the fixture corpus with ``--epochs 2 --dev-fraction 0.5`` and return the output path."""

    def _run(output: Path, *extra: str, seed: int = 7) -> Path:
        output.parent.mkdir(parents=True, exist_ok=True)
        argv = _args(inputs, output, "--epochs", "2", "--seed", str(seed), "--dev-fraction", "0.5", *extra)
        assert _trainer().main(argv, pipeline=pipeline) == 0
        return output

    return _run


def _metrics(output: Path) -> dict[str, Any]:
    return json.loads(Path(f"{output}.metrics.json").read_text())


def _checkpoint(output: Path) -> dict[str, Any]:
    return torch.load(output, map_location="cpu", weights_only=True)


def test_fake_pipeline_tags_names_and_runs_real_tokenization(pipeline: Any):
    """Sanity check on the fixture itself: spaCy tokenizes, the fake embedder fills vectors, fake NER tags names."""
    from lang3s.core.schema import File

    [[doc]] = list(
        pipeline([File(content="Alice met Bob in Paris. She smiled.", doc_id="d", metadata={"language": "en"})])
    )

    assert [e.content for e in doc.text.entities] == ["Alice", "Bob", "Paris", "She"]
    assert doc.text.tokens[0].embedding is not None
    assert doc.text.tokens[0].embedding.shape == (DIM,)


# --------------------------------------------------------------------------------------------------------------------
# AC2: CLI flags, defaults, and the module entry point
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_module_runs_as_main_and_lists_every_flag(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    monkeypatch.setattr(sys, "argv", ["train_coref_ranker", "--help"])

    with pytest.raises(SystemExit) as exc:
        runpy.run_module(MODULE, run_name="__main__")

    assert exc.value.code == 0
    out = capsys.readouterr().out
    for flag in ("--input", "--output", "--epochs", "--seed", "--dev-fraction"):
        assert flag in out


def test_input_is_required(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    with pytest.raises(SystemExit) as exc:
        _trainer().main(["--output", str(tmp_path / "coref.pt")], pipeline=_Explodes.__new__(_Explodes))

    assert exc.value.code not in (0, None)
    assert "--input" in capsys.readouterr().err


def test_defaults_seed_13_and_records_inputs(pipeline: Any, inputs: list[Path], tmp_path: Path):
    output = tmp_path / "out" / "coref.pt"
    output.parent.mkdir()

    assert _trainer().main(_args(inputs, output, "--epochs", "1"), pipeline=pipeline) == 0

    metrics = _metrics(output)
    assert metrics["seed"] == 13
    assert metrics["inputs"] == [str(p) for p in inputs]


def test_input_is_repeatable_and_directories_expand(pipeline: Any, corpus_dir: Path, tmp_path: Path):
    extra = tmp_path / "extra.jsonl"
    extra.write_text(json.dumps(_jsonl_record("Mary", "Tom")) + "\n")
    output = tmp_path / "out" / "coref.pt"
    output.parent.mkdir()

    argv = _args([corpus_dir, extra], output, "--epochs", "1", "--dev-fraction", "0.5")
    assert _trainer().main(argv, pipeline=pipeline) == 0

    assert _metrics(output)["inputs"] == [
        str(corpus_dir / "GUM_fixture.conll"),
        str(corpus_dir / "news.jsonl"),
        str(extra),
    ]


# --------------------------------------------------------------------------------------------------------------------
# AC2 / AC5: a missing input fails before any model loads
# --------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def no_models(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every model load (spaCy, embedder, NER) fail loudly."""
    import lang3s.nlp.pipeline.ner as ner_module
    from lang3s.nlp.pipeline.spacy import CoreLanguageProcessor

    monkeypatch.setattr("lang3s.nlp.pipeline.core.Embedder", _Explodes)
    monkeypatch.setattr(CoreLanguageProcessor, "get_pipeline", _Explodes.__call__)
    monkeypatch.setattr(ner_module, "get_ner_model", _Explodes)


@pytest.mark.usefixtures("no_models")
def test_missing_input_fails_before_the_pipeline_runs(
    inputs: list[Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    missing = tmp_path / "nope" / "missing.jsonl"
    output = tmp_path / "coref.pt"

    with pytest.raises(SystemExit) as exc:
        _trainer().main(_args([inputs[0], missing], output), pipeline=_Explodes.__new__(_Explodes))

    assert exc.value.code not in (0, None)
    assert str(missing) in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.usefixtures("no_models")
def test_missing_input_fails_before_the_default_pipeline_loads_models(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    missing = tmp_path / "missing.conll"

    with pytest.raises(SystemExit) as exc:
        _trainer().main(_args([missing], tmp_path / "coref.pt"))

    assert exc.value.code not in (0, None)
    assert str(missing) in capsys.readouterr().err


# --------------------------------------------------------------------------------------------------------------------
# AC2: discover_inputs
# --------------------------------------------------------------------------------------------------------------------


def test_discover_inputs_expands_directories_sorted_and_filters_extensions(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    for name in ("c.jsonl", "a.conll", "b.v4_gold_conll", "notes.txt", "d.json"):
        (data / name).write_text("")
    single = tmp_path / "z.jsonl"
    single.write_text("")

    found = _trainer().discover_inputs([single, data])

    assert found == [single, data / "a.conll", data / "b.v4_gold_conll", data / "c.jsonl"]


def test_discover_inputs_keeps_explicit_files_in_order(tmp_path: Path):
    files = [tmp_path / "b.jsonl", tmp_path / "a.conll"]
    for f in files:
        f.write_text("")

    assert _trainer().discover_inputs(files) == files


def test_read_corpus_tells_wikicoref_from_ontogum_by_extension(tmp_path: Path):
    """``.v4_gold_conll`` is checked before ``.conll``."""
    wiki = tmp_path / "doc.v4_gold_conll"
    wiki.write_text(
        "#begin document (wb/Doc); part 000\n"
        "wb/Doc\t0\t0\tAcme\tNNP\t*\t-\t-\t-\t-\t*\t(0)\n"
        "wb/Doc\t0\t1\tgrew\tVBD\t*\t-\t-\t-\t-\t*\t-\n"
        "\n#end document\n"
    )

    docs = _corpora().read_corpus(wiki)

    assert [(d.doc_id, d.source) for d in docs] == [("wb/Doc", "wikicoref")]


# --------------------------------------------------------------------------------------------------------------------
# AC2: split_documents splits whole documents with the seed
# --------------------------------------------------------------------------------------------------------------------


def _docs(n: int) -> list[Any]:
    corpora = _corpora()
    return [corpora.CorefDocument(doc_id=f"d{i}", source="jsonl", text=f"Doc {i}", clusters=[]) for i in range(n)]


def test_split_documents_is_deterministic_for_a_seed():
    trainer = _trainer()
    docs = _docs(10)

    assert trainer.split_documents(docs, 0.3, 13) == trainer.split_documents(docs, 0.3, 13)


def test_split_documents_partitions_whole_documents():
    train, dev = _trainer().split_documents(_docs(10), 0.3, 13)

    ids_train = [d.doc_id for d in train]
    ids_dev = [d.doc_id for d in dev]
    assert set(ids_train).isdisjoint(ids_dev)
    assert sorted(ids_train + ids_dev) == sorted(d.doc_id for d in _docs(10))
    assert len(ids_dev) in (3, 4)


def test_split_documents_depends_on_the_seed():
    trainer = _trainer()
    docs = _docs(10)

    splits = {tuple(sorted(d.doc_id for d in trainer.split_documents(docs, 0.3, seed)[1])) for seed in range(20)}

    assert len(splits) > 1


@pytest.mark.parametrize(("n", "fraction"), [(2, 0.1), (3, 0.01), (5, 0.99), (2, 0.9)])
def test_split_documents_keeps_at_least_one_document_on_each_side(n: int, fraction: float):
    train, dev = _trainer().split_documents(_docs(n), fraction, 13)

    assert len(train) >= 1
    assert len(dev) >= 1
    assert len(train) + len(dev) == n


# --------------------------------------------------------------------------------------------------------------------
# AC2: align_gold_mentions (design A)
# --------------------------------------------------------------------------------------------------------------------


@dataclass
class Tok:
    text: str
    pos: str
    dep: str
    head: int  # sentence-local; equal to the token's own index for the root


ALIGN_SENTENCES = [
    [
        Tok("Alice", "PROPN", "compound", 1),
        Tok("Smith", "PROPN", "nsubj", 2),
        Tok("met", "VERB", "ROOT", 2),
        Tok("the", "DET", "det", 5),
        Tok("Acme", "PROPN", "compound", 5),
        Tok("Corp", "PROPN", "dobj", 2),
        Tok("on", "ADP", "prep", 2),
        Tok("Monday", "PROPN", "pobj", 6),
        Tok(".", "PUNCT", "punct", 2),
    ],
    [
        Tok("She", "PRON", "nsubj", 1),
        Tok("praised", "VERB", "ROOT", 1),
        Tok("Bob", "PROPN", "dobj", 1),
        Tok(".", "PUNCT", "punct", 1),
    ],
    [
        Tok("Bob", "PROPN", "nsubj", 1),
        Tok("thanked", "VERB", "ROOT", 1),
        Tok("the", "DET", "det", 3),
        Tok("team", "NOUN", "dobj", 1),
        Tok(".", "PUNCT", "punct", 1),
    ],
]
# (start, end, value) in document token offsets
ALIGN_ENTITIES = [
    (0, 2, "Person"),
    (4, 6, "ORG"),
    (7, 8, "DATE"),
    (9, 10, "Person"),
    (11, 12, "Person"),
    (13, 14, "Person"),
]


def _align_doc() -> Document:
    flat = [t for sent in ALIGN_SENTENCES for t in sent]
    text = " ".join(t.text for t in flat)
    doc = Document.create_text_document(
        document_id="align", document_title="Align", text_content=text, document_metadata={"language": "en"}
    )
    char = 0
    offset = 0
    for s_idx, sent in enumerate(ALIGN_SENTENCES):
        doc.text.add_annotation(
            start=offset,
            end=offset + len(sent),
            type_=AnnotationTypes.SENTENCE,
            value="sentence",
            content=" ".join(t.text for t in sent),
            source="core",
            sentence_index=s_idx,
        )
        for local, t in enumerate(sent):
            doc.text.add_annotation(
                start=offset + local,
                end=offset + local + 1,
                type_=AnnotationTypes.TOKEN,
                value=t.pos,
                content=t.text,
                source="core",
                sentence_index=s_idx,
                embedding=_vec(t.text),
                metadata_json={
                    Metadata.RELATION: t.dep,
                    Metadata.HEAD: offset + t.head,
                    Metadata.LEMMA: t.text.lower(),
                    Metadata.START_CHAR: char,
                    Metadata.END_CHAR: char + len(t.text),
                },
            )
            char += len(t.text) + 1
        offset += len(sent)
    for start, end, value in ALIGN_ENTITIES:
        sent_idx = next(i for i, s in enumerate(doc.text.sentences) if s.start <= start < s.end)
        doc.text.add_annotation(
            start=start,
            end=end,
            type_=AnnotationTypes.ENTITY,
            value=value,
            content=" ".join(t.text for t in flat[start:end]),
            source="ner",
            sentence_index=sent_idx,
        )
    return doc


def _char_span(text: str, phrase: str, occurrence: int = 1) -> tuple[int, int]:
    start = -1
    for _ in range(occurrence):
        start = text.index(phrase, start + 1)
    return start, start + len(phrase)


def _align_case() -> tuple[Any, Document]:
    doc = _align_doc()
    t = doc.text.content
    clusters = [
        # "Smith" shares its head with "Alice Smith": the entity is used once. "She" is a pronoun: dropped.
        [_char_span(t, "Alice Smith"), _char_span(t, "Smith"), _char_span(t, "She")],
        # Gold "the Acme Corp" and the NER entity "Acme Corp" share the head "Corp".
        [_char_span(t, "the Acme Corp")],
        # DATE has no coref-eligible ontology mapping: dropped.
        [_char_span(t, "Monday")],
        [_char_span(t, "Bob"), _char_span(t, "Bob", 2)],
        # No entity at all: dropped.
        [_char_span(t, "the team")],
    ]
    coref_doc = _corpora().CorefDocument(doc_id="align", source="jsonl", text=t, clusters=clusters)
    return coref_doc, doc


def test_align_gold_mentions_matches_by_head_token_sorted_by_position():
    coref_doc, doc = _align_case()

    aligned, dropped = _trainer().align_gold_mentions(coref_doc, doc)

    assert [((e.start, e.end), cluster) for e, cluster in aligned] == [
        ((0, 2), 0),
        ((4, 6), 1),
        ((11, 12), 3),
        ((13, 14), 3),
    ]
    assert all(isinstance(e, TextAnnotation) and e.type_ == AnnotationTypes.ENTITY for e, _ in aligned)


def test_align_gold_mentions_counts_every_gold_mention_it_drops():
    coref_doc, doc = _align_case()

    aligned, dropped = _trainer().align_gold_mentions(coref_doc, doc)

    total = sum(len(c) for c in coref_doc.clusters)
    assert dropped == total - len(aligned) == 4


def test_align_gold_mentions_uses_each_entity_once_and_never_returns_ineligible_entities():
    from lang3s.nlp.pipeline.coref import is_ranker_mention

    coref_doc, doc = _align_case()

    aligned, _ = _trainer().align_gold_mentions(coref_doc, doc)

    ids = [e.id for e, _ in aligned]
    assert len(ids) == len(set(ids))
    assert all(is_ranker_mention(e, "en") for e, _ in aligned)
    assert not any(e.content in ("She", "Monday") for e, _ in aligned)


def test_align_gold_mentions_without_entities_drops_everything():
    coref_doc, doc = _align_case()
    doc.text.remove_annotations(sources=["ner"])

    aligned, dropped = _trainer().align_gold_mentions(coref_doc, doc)

    assert aligned == []
    assert dropped == sum(len(c) for c in coref_doc.clusters)


# --------------------------------------------------------------------------------------------------------------------
# AC2 / AC4 / AC5: a few training steps end to end
# --------------------------------------------------------------------------------------------------------------------


def test_training_writes_a_checkpoint_with_exactly_the_existing_keys(train: Callable[..., Path], tmp_path: Path):
    output = train(tmp_path / "out" / "coref.pt")

    checkpoint = _checkpoint(output)
    assert set(checkpoint) == CHECKPOINT_KEYS
    assert checkpoint["embedding_dim"] == DIM
    assert checkpoint["hidden_dim"] == 1024
    assert checkpoint["max_distance_bins"] == 10


def test_checkpoint_state_dict_fits_a_fresh_ranker_and_was_trained(train: Callable[..., Path], tmp_path: Path):
    from lang3s.nlp.pipeline.coref import FastCorefRanker

    checkpoint = _checkpoint(train(tmp_path / "out" / "coref.pt"))
    ranker = FastCorefRanker(embedding_dim=DIM, hidden_dim=1024, max_distance_bins=10)
    fresh = {k: v.clone() for k, v in ranker.state_dict().items()}

    ranker.load_state_dict(checkpoint["model_state_dict"])

    assert set(checkpoint["model_state_dict"]) == set(fresh)
    assert any(not torch.equal(checkpoint["model_state_dict"][k], fresh[k]) for k in fresh if k.startswith("scorer"))


def test_training_metrics_json_contents(train: Callable[..., Path], inputs: list[Path], tmp_path: Path):
    output = train(tmp_path / "out" / "coref.pt", seed=5)

    metrics = _metrics(output)
    assert metrics["seed"] == 5
    assert metrics["inputs"] == [str(p) for p in inputs]
    assert isinstance(metrics["dev_accuracy"], float)
    assert 0.0 <= metrics["dev_accuracy"] <= 1.0

    by_source = metrics["dev_accuracy_by_source"]
    assert by_source, "at least one dev source was evaluated"
    assert set(by_source) <= {"jsonl", "ontogum"}
    assert all(isinstance(v, float) and 0.0 <= v <= 1.0 for v in by_source.values())

    by_gender = metrics["dev_accuracy_by_gender_idx"]
    assert by_gender, "at least one dev gender_idx was evaluated"
    assert set(by_gender) <= {"0", "1", "2", "3", "4"}
    assert all(isinstance(v, float) and 0.0 <= v <= 1.0 for v in by_gender.values())


def test_training_logs_dropped_gold_mentions(
    train: Callable[..., Path], tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    with caplog.at_level(logging.DEBUG):
        train(tmp_path / "out" / "coref.pt")

    # Every fixture JSONL record has a gold "she" pronoun mention, which design A drops.
    assert any("drop" in r.getMessage().lower() and re.search(r"\b[1-9]\d*\b", r.getMessage()) for r in caplog.records)


def test_training_uses_the_inference_feature_builder(
    train: Callable[..., Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Features come from create_coref_mention on aligned, ranker-eligible entities (no pronouns)."""
    import lang3s.nlp.pipeline.coref as coref

    trainer = _trainer()
    real = coref.create_coref_mention
    seen: list[TextAnnotation] = []

    def spy(annotation: TextAnnotation) -> dict[str, Any]:
        seen.append(annotation)
        return real(annotation)

    monkeypatch.setattr(trainer, "create_coref_mention", spy)

    train(tmp_path / "out" / "coref.pt")

    assert seen, "training must build features with create_coref_mention"
    assert all(coref.is_ranker_mention(a, "en") for a in seen)
    assert not any(a.content.lower() in PRONOUNS for a in seen)


def test_training_pairs_come_from_the_shared_helper(
    train: Callable[..., Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import lang3s.nlp.pipeline.coref as coref

    trainer = _trainer()
    real = coref.build_candidate_pairs
    calls: list[dict[str, Any]] = []

    def spy(mentions: Any, features: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return real(mentions, features, **kwargs)

    monkeypatch.setattr(trainer, "build_candidate_pairs", spy)

    train(tmp_path / "out" / "coref.pt")

    assert calls
    assert all(c["max_antecedents"] == 50 and c["max_distance_bins"] == 10 for c in calls)


# --------------------------------------------------------------------------------------------------------------------
# AC4: the checkpoint loads unchanged through InDocumentCoref.load_coref_model
# --------------------------------------------------------------------------------------------------------------------


def test_checkpoint_round_trips_through_load_coref_model(
    train: Callable[..., Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from lang3s.nlp.pipeline.coref import InDocumentCoref

    monkeypatch.setattr(config, "root_dir", tmp_path / "root")
    config.models_dir.mkdir(parents=True)
    output = train(config.models_dir / "coref.pt")
    saved = _checkpoint(output)["model_state_dict"]

    loaded = InDocumentCoref.load_coref_model()

    state = loaded._model.state_dict()
    assert set(state) == set(saved)
    for key, tensor in saved.items():
        assert torch.equal(state[key], tensor), key
    assert loaded._model.embedding_dim == DIM


# --------------------------------------------------------------------------------------------------------------------
# AC4: atomic write
# --------------------------------------------------------------------------------------------------------------------


def test_successful_run_leaves_no_temp_files(train: Callable[..., Path], tmp_path: Path):
    output = train(tmp_path / "out" / "coref.pt")

    assert sorted(p.name for p in output.parent.iterdir()) == ["coref.pt", "coref.pt.metrics.json"]


def test_checkpoint_is_replaced_from_a_temp_file_in_the_same_directory(
    train: Callable[..., Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    real_replace = os.replace
    calls: list[tuple[Path, Path]] = []

    def spy(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        calls.append((Path(src), Path(dst)))
        real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", spy)
    output = tmp_path / "out" / "coref.pt"

    train(output)

    into_checkpoint = [src for src, dst in calls if dst == output]
    assert len(into_checkpoint) == 1
    assert into_checkpoint[0].parent == output.parent
    assert into_checkpoint[0] != output


def test_failed_training_leaves_an_existing_checkpoint_untouched(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from lang3s.nlp.pipeline.coref import FastCorefRanker

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    output = out_dir / "coref.pt"
    output.write_bytes(b"previous checkpoint")

    def boom(self: Any, *args: Any, **kwargs: Any) -> torch.Tensor:
        raise RuntimeError("training exploded")

    monkeypatch.setattr(FastCorefRanker, "batch_predict", boom)

    try:
        code = _trainer().main(_args(inputs, output, "--epochs", "1", "--dev-fraction", "0.5"), pipeline=pipeline)
    except RuntimeError:
        code = None
    assert code != 0

    assert output.read_bytes() == b"previous checkpoint"
    assert sorted(p.name for p in out_dir.iterdir()) == ["coref.pt"]


# --------------------------------------------------------------------------------------------------------------------
# AC4 / AC5: determinism
# --------------------------------------------------------------------------------------------------------------------


def test_two_runs_with_the_same_seed_are_identical(train: Callable[..., Path], tmp_path: Path):
    first = train(tmp_path / "run1" / "coref.pt", seed=11)
    second = train(tmp_path / "run2" / "coref.pt", seed=11)

    assert _metrics(first) == _metrics(second)
    a = _checkpoint(first)["model_state_dict"]
    b = _checkpoint(second)["model_state_dict"]
    assert set(a) == set(b)
    for key in a:
        assert torch.equal(a[key], b[key]), key


# --------------------------------------------------------------------------------------------------------------------
# AC6: README documents sources, licenses, and the command; nothing large is committed
# --------------------------------------------------------------------------------------------------------------------


def test_training_readme_lists_sources_licenses_and_command():
    readme = TRAINING_README.read_text(encoding="utf-8")

    for source in ("OntoGUM", "WikiCoref", "JSONL"):
        assert source in readme, source
    assert readme.lower().count("licen") >= 3
    assert "python -m lang3s.training.coref.train_coref_ranker" in readme
    for flag in ("--input", "--output"):
        assert flag in readme


def test_no_corpus_or_checkpoint_is_committed():
    try:
        tracked = subprocess.run(
            ["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, check=True, timeout=60
        ).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git is not available")

    offenders = [
        p for p in tracked if p.endswith((".pt", ".conll", ".v4_gold_conll")) or p.endswith(".pt.metrics.json")
    ]
    assert offenders == []


# --------------------------------------------------------------------------------------------------------------------
# Story 127: skip mentions whose gold antecedents are all hard-masked by FastCorefRanker
#
# Hand-built examples: every mention's features are fixed tensors, and ``CandidatePairs`` pairs each listed mention
# with every earlier mention (candidate k - 1 is score position k; position 0 is the dummy). A Masc (1) anaphor whose
# only gold antecedent is Neut (3) is masked: no model can score that antecedent above ``MASK_SCORE``.
# --------------------------------------------------------------------------------------------------------------------

MASC, FEM, NEUT = 1, 2, 3


def _ranker(seed: int = 0) -> Any:
    from lang3s.nlp.pipeline.coref import FastCorefRanker

    torch.manual_seed(seed)
    model = FastCorefRanker(embedding_dim=DIM, hidden_dim=16, max_distance_bins=10)
    model.eval()
    return model


def _no_dropout(model: Any) -> Any:
    for module in model.modules():
        if isinstance(module, torch.nn.Dropout):
            module.p = 0.0
    return model


def _pairs(genders: Sequence[int], seed: int = 0) -> Any:
    """Pair mention ``i`` with every mention ``j < i`` (in order) from hand-built features."""
    from lang3s.nlp.pipeline.coref import CandidatePairs

    gen = torch.Generator().manual_seed(seed)
    embs = torch.randn(len(genders), DIM, generator=gen)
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
        }

    distances = torch.tensor([min(i - j, 9) for i, j in zip(m_idx, c_idx)], dtype=torch.long)
    return CandidatePairs(
        mention_batch=batch(m_idx), candidate_batch=batch(c_idx), distances=distances, routing=routing
    )


def _example(genders: Sequence[int], golds: dict[int, Sequence[int]], source: str = "fixture", seed: int = 0) -> Any:
    """A ``TrainingExample`` whose targets are the mentions in ``golds`` (mention index -> gold score positions)."""
    from lang3s.training.coref.train_coref_ranker import TrainingExample

    pairs = _pairs(genders, seed)
    targets = [
        (torch.tensor(pairs.routing[i]), torch.tensor(list(gold)), set(gold)) for i, gold in sorted(golds.items())
    ]
    return TrainingExample(
        source=source,
        pairs=pairs,
        targets=targets,
        gender_idx=[genders[i] for i in sorted(golds)],
        embedding_dim=DIM,
    )


def _all_scores(model: Any, example: Any, k: int) -> torch.Tensor:
    """Scores of the ``k``-th target, dummy first, computed straight from the ranker."""
    pairs = example.pairs
    scores = model.batch_predict(pairs.mention_batch, pairs.candidate_batch, pairs.distances)
    indices = example.targets[k][0]
    return torch.cat([model.dummy_score.view(1), scores[indices]])


def _expected_loss(model: Any, example: Any, k: int) -> torch.Tensor:
    all_scores = _all_scores(model, example, k)
    gold = example.targets[k][1]
    return -torch.logsumexp(torch.log_softmax(all_scores, dim=0)[gold], dim=0)


# Mentions: 0 Paris (Neut), 1 Bob (Masc), 2 Tom (Masc).
GENDERS = [NEUT, MASC, MASC]
# Bob's only gold antecedent is Paris: masked.
FULLY_MASKED = {1: [1]}
# Tom's only gold antecedent is Bob: unmasked.
UNMASKED = {2: [2]}
# Tom's gold antecedents are Paris (masked) and Bob (unmasked).
PARTLY_MASKED = {2: [1, 2]}


def _grads(model: Any) -> dict[str, torch.Tensor]:
    return {
        name: (p.grad.detach().clone() if p.grad is not None else torch.zeros_like(p))
        for name, p in model.named_parameters()
        if p.requires_grad
    }


# AC1 / AC5: is_masked -------------------------------------------------------------------------------------------------


def test_is_masked_when_every_gold_position_scores_at_or_below_mask_score():
    from lang3s.nlp.pipeline.coref import MASK_SCORE
    from lang3s.training.coref.train_coref_ranker import is_masked

    scores = torch.tensor([0.0, MASK_SCORE, MASK_SCORE * 2, 1.5])

    assert is_masked(scores, {1}) is True
    assert is_masked(scores, {2}) is True
    assert is_masked(scores, {1, 2}) is True


def test_is_masked_is_false_when_any_gold_position_is_above_mask_score():
    from lang3s.nlp.pipeline.coref import MASK_SCORE
    from lang3s.training.coref.train_coref_ranker import is_masked

    scores = torch.tensor([0.0, MASK_SCORE, MASK_SCORE + 1.0, -3.0])

    assert is_masked(scores, {2}) is False
    assert is_masked(scores, {3}) is False
    assert is_masked(scores, {1, 3}) is False


def test_is_masked_is_never_true_for_a_dummy_gold_mention():
    from lang3s.nlp.pipeline.coref import MASK_SCORE
    from lang3s.training.coref.train_coref_ranker import is_masked

    all_masked = torch.tensor([MASK_SCORE, MASK_SCORE, MASK_SCORE])

    assert is_masked(all_masked, {0}) is False
    assert is_masked(all_masked, {0, 1}) is False


def test_is_masked_on_real_ranker_scores_for_a_masc_anaphor_with_a_neut_gold():
    from lang3s.training.coref.train_coref_ranker import is_masked

    model = _ranker()
    masked = _example(GENDERS, FULLY_MASKED)
    unmasked = _example(GENDERS, UNMASKED)
    partly = _example(GENDERS, PARTLY_MASKED)

    with torch.no_grad():
        assert is_masked(_all_scores(model, masked, 0), {1}) is True
        assert is_masked(_all_scores(model, unmasked, 0), {2}) is False
        assert is_masked(_all_scores(model, partly, 0), {1, 2}) is False


# AC1 / AC5: a fully masked mention adds nothing to the loss or its gradient -----------------------------------------


def test_mention_losses_excludes_and_counts_a_fully_masked_mention():
    from lang3s.training.coref.train_coref_ranker import mention_losses

    model = _ranker()

    losses, masked = mention_losses(model, _example(GENDERS, FULLY_MASKED))

    assert losses == []
    assert masked == 1


def test_mention_losses_keeps_unmasked_mentions_and_counts_only_masked_ones():
    from lang3s.training.coref.train_coref_ranker import mention_losses

    model = _ranker()
    example = _example(GENDERS, {**FULLY_MASKED, **UNMASKED})

    losses, masked = mention_losses(model, example)

    assert masked == 1
    assert len(losses) == 1
    assert torch.allclose(losses[0], _expected_loss(model, example, 1))


def test_document_loss_is_none_when_every_mention_is_masked():
    from lang3s.training.coref.train_coref_ranker import document_loss

    assert document_loss(_ranker(), _example(GENDERS, FULLY_MASKED)) is None


def test_document_loss_with_a_masked_mention_equals_the_unmasked_mention_loss_alone():
    from lang3s.training.coref.train_coref_ranker import document_loss

    model = _ranker()
    mixed = _example(GENDERS, {**FULLY_MASKED, **UNMASKED})
    alone = _example(GENDERS, UNMASKED)

    mixed_loss = document_loss(model, mixed)
    alone_loss = document_loss(model, alone)

    assert mixed_loss is not None and alone_loss is not None
    assert torch.isfinite(mixed_loss)
    assert torch.allclose(mixed_loss, alone_loss)
    assert torch.allclose(mixed_loss, _expected_loss(model, alone, 0))


def test_a_fully_masked_mention_adds_zero_gradient():
    from lang3s.training.coref.train_coref_ranker import document_loss

    model = _ranker()
    mixed = _example(GENDERS, {**FULLY_MASKED, **UNMASKED})
    alone = _example(GENDERS, UNMASKED)

    model.zero_grad(set_to_none=True)
    loss = document_loss(model, mixed)
    assert loss is not None
    loss.backward()
    mixed_grads = _grads(model)

    model.zero_grad(set_to_none=True)
    loss = document_loss(model, alone)
    assert loss is not None
    loss.backward()
    alone_grads = _grads(model)

    assert any(g.abs().sum() > 0 for g in alone_grads.values())
    for name, grad in alone_grads.items():
        assert torch.allclose(mixed_grads[name], grad), name


# AC1 / AC5: partly masked and dummy-gold mentions are trained as before -------------------------------------------


def test_a_partly_masked_mention_is_trained_on_its_unmasked_gold():
    from lang3s.training.coref.train_coref_ranker import mention_losses

    model = _ranker()
    example = _example(GENDERS, PARTLY_MASKED)

    losses, masked = mention_losses(model, example)

    assert masked == 0
    assert len(losses) == 1
    loss = losses[0]
    assert torch.isfinite(loss)
    all_scores = _all_scores(model, example, 0)
    log_probs = torch.log_softmax(all_scores, dim=0)
    assert torch.allclose(loss, -log_probs[2], atol=1e-5)
    assert torch.allclose(loss, -torch.logsumexp(log_probs[torch.tensor([1, 2])], dim=0), atol=1e-5)
    assert float(loss) < 100.0


def test_a_dummy_gold_mention_is_not_masked_even_if_every_candidate_is():
    from lang3s.nlp.pipeline.coref import MASK_SCORE
    from lang3s.training.coref.train_coref_ranker import document_loss, is_masked, mention_losses

    model = _ranker()
    # Bob (Masc) has only Paris (Neut) as a candidate, and no antecedent: gold is the dummy.
    example = _example(GENDERS, {1: [0]})
    all_scores = _all_scores(model, example, 0)
    assert float(all_scores[1]) <= MASK_SCORE

    losses, masked = mention_losses(model, example)

    assert is_masked(all_scores, {0}) is False
    assert masked == 0
    assert len(losses) == 1
    assert torch.allclose(losses[0], _expected_loss(model, example, 0))
    loss = document_loss(model, example)
    assert loss is not None and torch.isfinite(loss)


# AC1 / AC3 / AC5: train_ranker skips all-masked documents and averages over unmasked mentions ---------------------


@pytest.fixture
def optimizer_steps() -> Iterator[list[Any]]:
    """Record every optimizer step taken while the test runs."""
    from torch.optim.optimizer import register_optimizer_step_pre_hook

    steps: list[Any] = []
    handle = register_optimizer_step_pre_hook(lambda optimizer, args, kwargs: steps.append(optimizer))
    yield steps
    handle.remove()


def test_train_ranker_takes_no_step_for_a_document_whose_mentions_are_all_masked(optimizer_steps: list[Any]):

    from lang3s.training.coref.train_coref_ranker import train_ranker

    model = _ranker()
    before = {k: v.clone() for k, v in model.state_dict().items()}

    losses = train_ranker(model, [_example(GENDERS, FULLY_MASKED)], 2, random.Random(0))

    assert optimizer_steps == []
    assert len(losses) == 2
    for key, value in model.state_dict().items():
        assert torch.equal(value, before[key]), key


def test_train_ranker_steps_once_per_document_with_a_loss(optimizer_steps: list[Any]):

    from lang3s.training.coref.train_coref_ranker import train_ranker

    model = _ranker()
    examples = [
        _example(GENDERS, FULLY_MASKED, seed=1),
        _example(GENDERS, {**FULLY_MASKED, **UNMASKED}, seed=2),
        _example(GENDERS, PARTLY_MASKED, seed=3),
    ]

    train_ranker(model, examples, 3, random.Random(0))

    assert len(optimizer_steps) == 2 * 3


def test_train_ranker_epoch_loss_is_the_mean_over_unmasked_mentions(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """With a zero learning rate and no dropout the model is fixed, so the epoch loss is exactly computable."""

    trainer = _trainer()
    monkeypatch.setattr(trainer, "LEARNING_RATE", 0.0)
    model = _no_dropout(_ranker())
    # Doc A: one unmasked mention. Doc B: three unmasked mentions and one masked one.
    doc_a = _example(GENDERS, UNMASKED, seed=1)
    b_genders = [NEUT, MASC, MASC, FEM, MASC]
    doc_b = _example(b_genders, {1: [1], 2: [2], 3: [0], 4: [3, 2]}, seed=2)
    with torch.no_grad():
        expected_terms = [float(_expected_loss(model, doc_a, 0))] + [
            float(_expected_loss(model, doc_b, k)) for k in (1, 2, 3)
        ]
    expected = sum(expected_terms) / 4
    per_document = (expected_terms[0] + sum(expected_terms[1:]) / 3) / 2
    assert abs(expected - per_document) > 1e-3, "fixture must tell the two averages apart"

    with caplog.at_level(logging.INFO, logger=MODULE):
        losses = trainer.train_ranker(model, [doc_a, doc_b], 1, random.Random(0))

    assert len(losses) == 1
    assert losses[0] == pytest.approx(expected, rel=1e-4)
    logged = [r.getMessage() for r in caplog.records if "loss" in r.getMessage().lower()]
    assert any(f"{losses[0]:.4f}" in message for message in logged), logged


def test_train_ranker_loss_with_one_percent_masked_is_below_the_uniform_bound():

    trainer = _trainer()
    model = _ranker()
    # 99 unmasked mentions (Tom -> Bob) and 1 masked mention (Bob -> Paris), one mention per document.
    examples = [_example(GENDERS, UNMASKED, seed=i) for i in range(99)] + [_example(GENDERS, FULLY_MASKED, seed=99)]

    losses = trainer.train_ranker(model, examples, 1, random.Random(0))

    assert len(losses) == 1
    assert math.isfinite(losses[0])
    assert 0.0 < losses[0] < math.log(trainer.MAX_ANTECEDENTS + 1)


# AC2 / AC5: count_masked and evaluate ----------------------------------------------------------------------------


def test_count_masked_counts_masked_mentions_across_documents():
    from lang3s.training.coref.train_coref_ranker import count_masked

    model = _ranker()
    examples = [
        _example(GENDERS, FULLY_MASKED, seed=1),
        _example(GENDERS, {**FULLY_MASKED, **UNMASKED}, seed=2),
        _example(GENDERS, PARTLY_MASKED, seed=3),
        _example(GENDERS, {1: [0]}, seed=4),
        _example([NEUT, MASC, NEUT, FEM], {1: [1], 3: [1, 3]}, seed=5),
    ]

    count = count_masked(model, examples)

    assert isinstance(count, int)
    assert count == 4


def test_count_masked_is_zero_without_examples_and_builds_no_graph():
    from lang3s.training.coref.train_coref_ranker import count_masked

    model = _ranker()

    assert count_masked(model, []) == 0
    assert count_masked(model, [_example(GENDERS, UNMASKED)]) == 0
    assert all(p.grad is None for p in model.parameters())


def test_evaluate_counts_masked_dev_mentions_as_wrong():
    from lang3s.training.coref.train_coref_ranker import evaluate

    model = _ranker()
    # Masked: Bob (Masc) -> Paris (Neut), never a hit. Easy: Paris (Neut) after Bob (Masc), gold is the dummy and its
    # only candidate is masked, so the argmax is always the dummy.
    masked = _example([NEUT, MASC], {1: [1]}, source="wikinews", seed=1)
    easy = _example([MASC, NEUT], {1: [0]}, source="wikinews", seed=2)

    metrics = evaluate(model, [masked, easy])

    assert metrics["dev_accuracy"] == pytest.approx(0.5)
    assert metrics["dev_accuracy_by_source"] == {"wikinews": pytest.approx(0.5)}
    assert metrics["dev_accuracy_by_gender_idx"] == {"1": 0.0, "3": 1.0}


def test_evaluate_with_only_masked_dev_mentions_scores_zero():
    from lang3s.training.coref.train_coref_ranker import evaluate

    metrics = evaluate(_ranker(), [_example([NEUT, MASC], {1: [1]})])

    assert metrics["dev_accuracy"] == 0.0
    assert metrics["dev_accuracy_by_source"] == {"fixture": 0.0}


# AC2 / AC4: main end to end -------------------------------------------------------------------------------------


def _masked_record(source: str | None = "wikinews") -> dict[str, Any]:
    """Bob (Masc) is gold-linked only to Paris (Neut): exactly one masked mention per document."""
    record: dict[str, Any] = {
        "generated_text": '<m c="1">Paris</m> met <m c="2">Alice</m>. <m c="1">Bob</m> waved.',
    }
    if source is not None:
        record["source"] = source
    return record


def _run_main(pipeline: Any, inputs: Sequence[Path], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    argv = _args(inputs, output, "--epochs", "1", "--seed", "7", "--dev-fraction", "0.5")
    assert _trainer().main(argv, pipeline=pipeline) == 0


def test_main_writes_masked_mention_counts_to_the_metrics(pipeline: Any, tmp_path: Path):
    corpus = tmp_path / "masked.jsonl"
    corpus.write_text("".join(json.dumps(_masked_record()) + "\n" for _ in range(4)))
    output = tmp_path / "out" / "coref.pt"

    _run_main(pipeline, [corpus], output)

    metrics = _metrics(output)
    assert type(metrics["masked_train_mentions"]) is int
    assert type(metrics["masked_dev_mentions"]) is int
    # Four documents split 2/2, each with exactly one masked mention (Bob -> Paris).
    assert metrics["masked_train_mentions"] == 2
    assert metrics["masked_dev_mentions"] == 2
    # Bob is never a hit and Alice (dummy gold, Fem) is: the masked dev mentions stay in the denominator.
    assert metrics["dev_accuracy"] <= 0.5
    assert metrics["dev_accuracy_by_gender_idx"].get("1", 0.0) == 0.0


def test_main_logs_the_masked_mention_counts(pipeline: Any, tmp_path: Path, caplog: pytest.LogCaptureFixture):
    # Five masked documents with --dev-fraction 0.5: round(2.5) == 2 dev documents, so 3 train and 2 dev masked
    # mentions whatever the seed shuffles (every document is identical).
    corpus = tmp_path / "masked.jsonl"
    corpus.write_text("".join(json.dumps(_masked_record()) + "\n" for _ in range(5)))
    output = tmp_path / "out" / "coref.pt"

    with caplog.at_level(logging.INFO):
        _run_main(pipeline, [corpus], output)

    metrics = _metrics(output)
    train_count, dev_count = metrics["masked_train_mentions"], metrics["masked_dev_mentions"]
    assert (train_count, dev_count) == (3, 2)
    logged = [
        (int(match.group(1)), int(match.group(2)))
        for record in caplog.records
        if "masked" in record.getMessage().lower()
        and (match := re.search(r"(\d+) train, (\d+) dev", record.getMessage()))
    ]
    assert (train_count, dev_count) in logged, [r.getMessage() for r in caplog.records]


def test_main_reports_zero_masked_mentions_for_the_standard_fixture(train: Callable[..., Path], tmp_path: Path):
    # Every fixture cluster is gender-consistent (a female name with "she", a male name, Paris alone; Mary, Tom and
    # Paris in the CoNLL file), so no gold antecedent is ever hard-masked.
    metrics = _metrics(train(tmp_path / "out" / "coref.pt"))

    assert type(metrics["masked_train_mentions"]) is int
    assert type(metrics["masked_dev_mentions"]) is int
    assert metrics["masked_train_mentions"] == 0
    assert metrics["masked_dev_mentions"] == 0


def test_dev_accuracy_by_source_names_wikinews_records(pipeline: Any, tmp_path: Path):
    corpus = tmp_path / "wikinews_llm.jsonl"
    corpus.write_text("".join(json.dumps({**_jsonl_record(a, b), "source": "wikinews"}) + "\n" for a, b in PAIRS))
    output = tmp_path / "out" / "coref.pt"

    _run_main(pipeline, [corpus], output)

    assert set(_metrics(output)["dev_accuracy_by_source"]) == {"wikinews"}


def test_dev_accuracy_by_source_falls_back_to_jsonl_without_a_source_field(pipeline: Any, tmp_path: Path):
    corpus = tmp_path / "plain.jsonl"
    corpus.write_text("".join(json.dumps(_jsonl_record(a, b)) + "\n" for a, b in PAIRS))
    output = tmp_path / "out" / "coref.pt"

    _run_main(pipeline, [corpus], output)

    assert set(_metrics(output)["dev_accuracy_by_source"]) == {"jsonl"}
