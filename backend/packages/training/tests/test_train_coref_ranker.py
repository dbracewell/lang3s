"""Story 125 (AC2, AC4, AC5, AC6): ``python -m lang3s.training.coref.train_coref_ranker``.

The trainer reads coreference corpora, runs the real ``lang3s.nlp`` pipeline (spaCy tokenization, embedding, heavy
tagger, NER), trains ``FastCorefRanker`` on CPU, and writes ``coref.pt`` (atomically) plus ``coref.pt.metrics.json``.

Story 129 replaces the entity-only examples with the hybrid neural pass's examples. Interface under test (approved
design):

- Per document: ``CorefState(extract_sieve_mentions(doc), language_code=doc.language)``, then
  ``run_sieve_stage(state, doc)``, ``iter_anaphor_examples(state, max_antecedents=50, max_distance_bins=10)`` and
  ``batch_anaphor_examples``; the trainer calls each through its module-level name.
- ``align_gold_mentions(coref_doc, document, mentions) -> GoldAlignment`` aligns gold spans to sieve mentions by head
  token (each mention used once, the exact span preferred). ``GoldAlignment.clusters`` maps the sieve mention index to
  its gold cluster index and ``GoldAlignment.counts`` maps every kind (``"entity"``, ``"nominal"``, ``"pronoun"``) to
  ``{"aligned": n, "dropped": n}``. An aligned mention's kind comes from the sieve mention (``is_entity``, then
  ``is_pronoun``, else nominal); a dropped one is ``"entity"`` when its head token lies inside a document entity, else
  ``"pronoun"`` when its head token is a ``PRON``, else ``"nominal"``.
- ``build_document(coref_doc, document) -> CachedDocument`` builds one annotated document's example: per anaphor, its
  pair indices and gold score positions (candidate ``k`` is position ``k + 1``; position 0 is the dummy, the target of
  every anaphor without a gold antecedent among its candidates), ``TrainingExample.kinds`` (``"entity"`` or
  ``"nominal"`` per anaphor) and ``CachedDocument.gold_counts`` (the ``GoldAlignment.counts``).
- ``evaluate`` adds ``dev_accuracy_by_kind``; the metrics JSON adds ``gold_mentions`` (the summed ``gold_counts`` of
  every train and dev document); the checkpoint adds ``"example_format": "hybrid-v1"``.
- The default pipeline is ``build_pipeline(steps=[heavy_tagger_step, ner_pipeline_step])``. Story 139: those steps
  come from ``lang3s.nlp.pipeline.core.pre_coref_steps()`` (looked up on that module when the pipeline is built).

Story 130 trains the version-2 ranker: the checkpoint adds ``"feature_version": 2`` and ``"meta_dim"`` (16), and the
loss, ``evaluate`` and ``count_masked`` put each anaphor's own ``model.no_antecedent_scores(mention_batch)`` score
(the row of the anaphor's first pair) at position 0 instead of the global ``dummy_score``.

Offline: the Embedder is a deterministic fake (dimension 8), NER is a fake pipeline step that tags a fixed set of
names, the gender lexicon is the bundled one, ``config.root_dir`` points at ``tmp_path``, and spaCy tokenization uses
the locked ``en_core_web_sm`` workspace dependency. No model is downloaded and no GPU is used. The module under test
is imported in each test, so its absence fails the tests here without breaking collection elsewhere.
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
from lang3s.nlp.pipeline.coref.gender_lexicon import get_gender_lexicon
from lang3s.nlp.pipeline.typedefs import PipelineDocument
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

MODULE = "lang3s.training.coref.train_coref_ranker"
DIM = 8
CHECKPOINT_KEYS = {
    "embedding_dim",
    "hidden_dim",
    "max_distance_bins",
    "model_state_dict",
    "example_format",
    # Story 130
    "feature_version",
    "meta_dim",
    # Story 141: the dev-calibrated margin a merge must beat (``None`` when no threshold reaches the target precision)
    "merge_threshold",
}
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

    ``config.root_dir`` points under ``tmp_path``, so nothing on the developer's machine is read. The shared lexicon
    cache is cleared before and after, so each test loads its own copy of the bundled data.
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


# Story 129: organizations (and a date) the extra fake NER tags, for documents with nominal aliases.
EXTRA_ENTITIES = {"Apple": "ORG", "Samsung": "ORG", "Monday": "DATE"}


def fake_org_ner_step(docs: list[PipelineDocument], tasks: Iterable[str] | None = None) -> None:
    """``fake_ner_step`` plus ``EXTRA_ENTITIES`` (organizations and a date)."""
    fake_ner_step(docs, tasks)
    for pdoc in docs:
        doc = pdoc.document if isinstance(pdoc, PipelineDocument) else pdoc
        for token in list(doc.text.tokens):
            value = EXTRA_ENTITIES.get(token.content)
            if value is None:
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


@pytest.fixture
def org_pipeline() -> Any:
    from lang3s.nlp.pipeline.core import build_pipeline

    return build_pipeline(steps=[fake_org_ner_step])


# Sieve mentions after the sieve stage: Apple 0 (entity), Samsung 1 (entity), The tech giant 2 (nominal), It 3
# (pronoun). "Monday" (a DATE) and the pleonastic "It rained" are no mentions, and no mention heads "won". Anaphors:
# Samsung (candidate Apple, gold: the dummy) and The tech giant (candidates Apple and Samsung, gold: Apple).
# Gold mentions: entity 2 aligned (Apple, Samsung) and 1 dropped (Monday); nominal 1 aligned (The tech giant) and 1
# dropped (won); pronoun 1 aligned (It grew) and 1 dropped (It rained).
APPLE_TEXT = (
    '<m c="1">Apple</m> sued <m c="2">Samsung</m> on <m c="4">Monday</m>. '
    '<m c="1">The tech giant</m> <m c="3">won</m>. <m c="1">It</m> grew. <m c="5">It</m> rained.'
)
APPLE_GOLD_COUNTS = {
    "entity": {"aligned": 2, "dropped": 1},
    "nominal": {"aligned": 1, "dropped": 1},
    "pronoun": {"aligned": 1, "dropped": 1},
}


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
# Story 129 AC2: align_gold_mentions aligns gold mentions to sieve mentions by head token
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
# (start, end, value) in document token offsets; "She" (9) is no entity, so a dropped "She" is a dropped pronoun.
ALIGN_ENTITIES = [
    (0, 2, "Person"),
    (4, 6, "ORG"),
    (7, 8, "DATE"),
    (11, 12, "Person"),
    (13, 14, "Person"),
]
# The sieve mentions of the document: (start, end, head token, flags). "the Acme Corp" is a non-entity NP sharing its
# head "Corp" with the entity "Acme Corp"; "Monday" (a DATE) is no mention, as in ``extract_sieve_mentions``.
ALIGN_MENTIONS: list[tuple[str, int, int, int, dict[str, bool]]] = [
    ("Alice Smith", 0, 2, 1, {"is_entity": True, "is_proper": True}),
    ("the Acme Corp", 3, 6, 5, {}),
    ("Acme Corp", 4, 6, 5, {"is_entity": True, "is_proper": True}),
    ("She", 9, 10, 9, {"is_pronoun": True}),
    ("Bob", 11, 12, 11, {"is_entity": True, "is_proper": True}),
    ("Bob", 13, 14, 13, {"is_entity": True, "is_proper": True}),
    ("the team", 15, 17, 16, {}),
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


def _align_mentions(doc: Document, skip: Sequence[str] = ()) -> list[Any]:
    """The hand-built sieve mentions of ``doc`` (without the ``skip`` texts), indexed in order."""
    from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention

    tokens = doc.text.tokens
    specs = [spec for spec in ALIGN_MENTIONS if spec[0] not in skip]
    return [
        SieveMention(
            index=i,
            start=start,
            end=end,
            sentence_index=tokens[start].sentence_index,
            text=text,
            head=tokens[head],
            **flags,
        )
        for i, (text, start, end, head, flags) in enumerate(specs)
    ]


def _char_span(text: str, phrase: str, occurrence: int = 1) -> tuple[int, int]:
    start = -1
    for _ in range(occurrence):
        start = text.index(phrase, start + 1)
    return start, start + len(phrase)


def _align_case() -> tuple[Any, Document]:
    doc = _align_doc()
    t = doc.text.content
    clusters = [
        # "Smith" shares its head with "Alice Smith", whose mention is used once: a dropped entity mention.
        [_char_span(t, "Alice Smith"), _char_span(t, "Smith"), _char_span(t, "She")],
        # The exact non-entity NP "the Acme Corp" wins over the entity "Acme Corp" with the same head.
        [_char_span(t, "the Acme Corp")],
        # No sieve mention heads "Monday", which lies inside a DATE entity: a dropped entity mention.
        [_char_span(t, "Monday")],
        [_char_span(t, "Bob"), _char_span(t, "Bob", 2)],
        # A non-entity noun phrase aligns too.
        [_char_span(t, "the team")],
        # No mention heads the verb "praised": a dropped nominal mention.
        [_char_span(t, "praised")],
    ]
    coref_doc = _corpora().CorefDocument(doc_id="align", source="jsonl", text=t, clusters=clusters)
    return coref_doc, doc


def _counts(entity: tuple[int, int], nominal: tuple[int, int], pronoun: tuple[int, int]) -> dict[str, dict[str, int]]:
    return {
        kind: {"aligned": aligned, "dropped": dropped}
        for kind, (aligned, dropped) in (("entity", entity), ("nominal", nominal), ("pronoun", pronoun))
    }


def test_align_gold_mentions_maps_sieve_mentions_to_gold_clusters_by_head_token():
    coref_doc, doc = _align_case()

    alignment = _trainer().align_gold_mentions(coref_doc, doc, _align_mentions(doc))

    assert isinstance(alignment, _trainer().GoldAlignment)
    # Alice Smith, the Acme Corp, She, Bob, Bob, the team; "Acme Corp" (2) stays unused.
    assert alignment.clusters == {0: 0, 1: 1, 3: 0, 4: 3, 5: 3, 6: 4}


def test_align_gold_mentions_counts_aligned_and_dropped_mentions_per_kind():
    coref_doc, doc = _align_case()

    alignment = _trainer().align_gold_mentions(coref_doc, doc, _align_mentions(doc))

    assert alignment.counts == _counts(entity=(3, 2), nominal=(2, 1), pronoun=(1, 0))
    total = sum(len(c) for c in coref_doc.clusters)
    assert sum(c["aligned"] + c["dropped"] for c in alignment.counts.values()) == total


def test_align_gold_mentions_uses_each_sieve_mention_at_most_once():
    coref_doc, doc = _align_case()

    alignment = _trainer().align_gold_mentions(coref_doc, doc, _align_mentions(doc))

    # "Alice Smith" and "Smith" share the head "Smith": only the first gold mention gets mention 0.
    assert list(alignment.clusters).count(0) == 1
    assert alignment.clusters[0] == 0
    assert len(alignment.clusters) == 6


def test_align_gold_mentions_prefers_the_exact_span():
    doc = _align_doc()
    t = doc.text.content
    corpora = _corpora()
    mentions = _align_mentions(doc)

    nominal = corpora.CorefDocument(doc_id="a", source="jsonl", text=t, clusters=[[_char_span(t, "the Acme Corp")]])
    entity = corpora.CorefDocument(doc_id="b", source="jsonl", text=t, clusters=[[_char_span(t, "Acme Corp")]])

    assert _trainer().align_gold_mentions(nominal, doc, mentions).clusters == {1: 0}
    assert _trainer().align_gold_mentions(entity, doc, mentions).clusters == {2: 0}


def test_align_gold_mentions_aligns_non_entity_noun_phrases():
    coref_doc, doc = _align_case()
    mentions = _align_mentions(doc)

    alignment = _trainer().align_gold_mentions(coref_doc, doc, mentions)

    nominal = [i for i in sorted(alignment.clusters) if not mentions[i].is_entity and not mentions[i].is_pronoun]
    assert [mentions[i].text for i in nominal] == ["the Acme Corp", "the team"]


def test_align_gold_mentions_counts_a_gold_pronoun_without_a_mention_as_a_dropped_pronoun():
    coref_doc, doc = _align_case()

    alignment = _trainer().align_gold_mentions(coref_doc, doc, _align_mentions(doc, skip=("She",)))

    assert alignment.counts == _counts(entity=(3, 2), nominal=(2, 1), pronoun=(0, 1))
    # Re-indexed without "She": Alice Smith, the Acme Corp, Acme Corp, Bob, Bob, the team.
    assert alignment.clusters == {0: 0, 1: 1, 3: 3, 4: 3, 5: 4}


def test_align_gold_mentions_without_mentions_drops_everything_by_kind():
    coref_doc, doc = _align_case()

    alignment = _trainer().align_gold_mentions(coref_doc, doc, [])

    assert alignment.clusters == {}
    # Entity heads: Alice Smith, Smith, the Acme Corp (head "Corp"), Monday, Bob, Bob. Nominal: the team, praised.
    assert alignment.counts == _counts(entity=(0, 6), nominal=(0, 2), pronoun=(0, 1))


def test_align_gold_mentions_without_gold_mentions_aligns_nothing():
    doc = _align_doc()
    coref_doc = _corpora().CorefDocument(doc_id="none", source="jsonl", text=doc.text.content, clusters=[])

    alignment = _trainer().align_gold_mentions(coref_doc, doc, _align_mentions(doc))

    assert alignment.clusters == {}
    assert alignment.counts == _counts(entity=(0, 0), nominal=(0, 0), pronoun=(0, 0))


def test_align_gold_mentions_falls_back_to_an_unused_head_match_when_the_exact_span_is_taken():
    doc = _align_doc()
    t = doc.text.content
    # Two gold mentions share the span "the Acme Corp": the first takes its exact mention (1), so the second takes the
    # remaining unused mention with the head "Corp", the entity "Acme Corp" (2), rather than being dropped.
    span = _char_span(t, "the Acme Corp")
    coref_doc = _corpora().CorefDocument(doc_id="taken", source="jsonl", text=t, clusters=[[span], [span]])

    alignment = _trainer().align_gold_mentions(coref_doc, doc, _align_mentions(doc))

    assert alignment.clusters == {1: 0, 2: 1}
    assert alignment.counts == _counts(entity=(1, 0), nominal=(1, 0), pronoun=(0, 0))


@pytest.mark.parametrize("where", ["whitespace", "past_the_end"])
def test_align_gold_mentions_drops_a_gold_span_covering_no_token_as_a_nominal(where: str):
    doc = _align_doc()
    t = doc.text.content
    base, _ = _align_case()
    # A single space between "Smith" and "met", or a span past the last token.
    if where == "whitespace":
        gap = _char_span(t, "Smith")[1]
        empty = (gap, gap + 1)
        assert t[gap] == " "
    else:
        empty = (len(t), len(t) + 3)
    coref_doc = _corpora().CorefDocument(doc_id="empty", source="jsonl", text=t, clusters=[*base.clusters, [empty]])

    alignment = _trainer().align_gold_mentions(coref_doc, doc, _align_mentions(doc))

    # Unchanged from the base case apart from one more dropped nominal.
    assert alignment.clusters == {0: 0, 1: 1, 3: 0, 4: 3, 5: 3, 6: 4}
    assert alignment.counts == _counts(entity=(3, 2), nominal=(2, 2), pronoun=(1, 0))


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
    assert checkpoint["example_format"] == "hybrid-v1"
    assert checkpoint["feature_version"] == 2
    assert checkpoint["meta_dim"] == 16


def test_checkpoint_state_dict_fits_a_fresh_ranker_and_was_trained(train: Callable[..., Path], tmp_path: Path):
    # Story 135 (AC4): the written checkpoint is read back with the shared ``load_ranker``.
    from lang3s.nlp.pipeline.coref.ranker import FastCorefRanker, load_ranker

    output = train(tmp_path / "out" / "coref.pt")
    checkpoint = _checkpoint(output)
    torch.manual_seed(0)
    fresh_ranker = FastCorefRanker(
        embedding_dim=DIM, hidden_dim=1024, meta_dim=16, max_distance_bins=10, feature_version=2
    )
    fresh = {k: v.clone() for k, v in fresh_ranker.state_dict().items()}

    ranker = load_ranker(output, "cpu")

    assert isinstance(ranker, FastCorefRanker)
    assert ranker.training is False
    assert ranker.feature_version == 2
    assert ranker.embedding_dim == DIM
    loaded = ranker.state_dict()
    assert set(loaded) == set(checkpoint["model_state_dict"]) == set(fresh)
    for key, tensor in checkpoint["model_state_dict"].items():
        assert torch.equal(loaded[key], tensor), key
    assert any(not torch.equal(checkpoint["model_state_dict"][k], fresh[k]) for k in fresh if k.startswith("scorer"))


def _fixed_batch(n: int, seed: int) -> dict[str, torch.Tensor]:
    gen = torch.Generator().manual_seed(seed)
    return {
        "emb": torch.randn(n, DIM, generator=gen),
        "head_emb": torch.randn(n, DIM, generator=gen),
        "pos_idx": torch.tensor([12, 8, 11, 12][:n], dtype=torch.long),
        "ner_idx": torch.tensor([1, 0, 0, 1][:n], dtype=torch.long),
        "gender_idx": torch.tensor([2, 3, 0, 1][:n], dtype=torch.long),
        "det_idx": torch.tensor([1, 2, 0, 1][:n], dtype=torch.long),
        "number_idx": torch.tensor([1, 1, 2, 0][:n], dtype=torch.long),
    }


def test_load_ranker_scores_a_fixed_batch_like_the_in_memory_ranker_that_wrote_the_checkpoint(
    train: Callable[..., Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Story 135 (AC4): ``load_ranker`` rebuilds the trained ranker exactly (small ranker, CPU, no download)."""
    from lang3s.nlp.pipeline.coref.ranker import load_ranker

    trainer = _trainer()
    trained: list[Any] = []
    real_train_ranker = trainer.train_ranker

    def capture(model: Any, *args: Any, **kwargs: Any) -> Any:
        trained.append(model)
        return real_train_ranker(model, *args, **kwargs)

    monkeypatch.setattr(trainer, "train_ranker", capture)
    output = train(tmp_path / "out" / "coref.pt")
    [in_memory] = trained
    in_memory.eval()

    loaded = load_ranker(output, "cpu")

    assert loaded is not None
    m, c = _fixed_batch(4, seed=11), _fixed_batch(4, seed=12)
    distances = torch.tensor([0, 1, 3, 9], dtype=torch.long)
    with torch.no_grad():
        expected_pairs = in_memory.batch_predict(m, c, distances)
        expected_none = in_memory.no_antecedent_scores(m)
        pairs = loaded.batch_predict(m, c, distances)
        none = loaded.no_antecedent_scores(m)
    assert torch.equal(pairs, expected_pairs)
    assert torch.equal(none, expected_none)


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


def test_training_logs_dropped_gold_mentions(org_pipeline: Any, tmp_path: Path, caplog: pytest.LogCaptureFixture):
    corpus = tmp_path / "apple.jsonl"
    corpus.write_text("".join(json.dumps({"generated_text": APPLE_TEXT}) + "\n" for _ in range(2)))

    with caplog.at_level(logging.DEBUG):
        _run_main(org_pipeline, [corpus], tmp_path / "out" / "coref.pt")

    # Each document has 7 gold mentions, of which Monday, won and the pleonastic "It" align with no sieve mention.
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Dropped")]
    assert lines, [r.getMessage() for r in caplog.records]
    assert re.search(r"\b6\b", lines[-1]) and re.search(r"\b14\b", lines[-1]), lines[-1]


def test_training_builds_examples_with_the_shared_sieve_builder(
    train: Callable[..., Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Story 129 AC2: sieve mentions, the sieve stage on a CorefState, then the shared example builder."""
    from lang3s.nlp.pipeline.coref.neural_examples import iter_anaphor_examples, run_sieve_stage
    from lang3s.nlp.pipeline.coref.sieve_mentions import extract_sieve_mentions
    from lang3s.nlp.pipeline.coref.sieve_state import CorefState

    trainer = _trainer()
    extracted: list[Document] = []
    sieved: list[tuple[Any, Document]] = []
    built: list[tuple[Any, dict[str, Any]]] = []

    def spy_extract(document: Document) -> Any:
        extracted.append(document)
        return extract_sieve_mentions(document)

    def spy_sieve(state: Any, document: Document) -> None:
        sieved.append((state, document))
        run_sieve_stage(state, document)

    def spy_iter(state: Any, *args: Any, **kwargs: Any) -> Any:
        built.append((state, kwargs))
        return iter_anaphor_examples(state, *args, **kwargs)

    monkeypatch.setattr(trainer, "extract_sieve_mentions", spy_extract)
    monkeypatch.setattr(trainer, "run_sieve_stage", spy_sieve)
    monkeypatch.setattr(trainer, "iter_anaphor_examples", spy_iter)

    train(tmp_path / "out" / "coref.pt")

    n_docs = len(PAIRS) + 1
    assert len(extracted) == len(sieved) == n_docs
    assert [document for _, document in sieved] == extracted
    assert all(isinstance(state, CorefState) for state, _ in sieved)
    # Story 142 AC1: the shared builder also runs once per document on a pre-sieve state (never sieved).
    built_states = [state for state, _ in built]
    assert len(built) == 2 * n_docs
    sieved_states = [state for state, _ in sieved]
    assert all(sum(state is s for s in built_states) == 1 for state in sieved_states)
    assert all(isinstance(state, CorefState) for state in built_states)
    assert all(kwargs.get("max_antecedents", 50) == 50 for _, kwargs in built)
    assert all(kwargs.get("max_distance_bins", 10) == 10 for _, kwargs in built)


def test_training_flattens_examples_with_the_shared_batcher(
    train: Callable[..., Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from lang3s.nlp.pipeline.coref.neural_examples import batch_anaphor_examples

    trainer = _trainer()
    batched: list[Any] = []
    entries: list[Any] = []
    real_build = trainer.build_document

    def spy(examples: Any) -> Any:
        pairs = batch_anaphor_examples(examples)
        batched.append(pairs)
        return pairs

    def spy_build(coref_doc: Any, document: Document) -> Any:
        entry = real_build(coref_doc, document)
        entries.append(entry)
        return entry

    monkeypatch.setattr(trainer, "batch_anaphor_examples", spy)
    monkeypatch.setattr(trainer, "build_document", spy_build)

    train(tmp_path / "out" / "coref.pt")

    # Every JSONL document has one post-sieve anaphor ("The city"); the CoNLL document has none.
    assert [len(e.example.targets) for e in entries if e.example is not None] == [1] * len(PAIRS)
    # Story 142: post-sieve and pre-sieve examples are both flattened by the shared batcher.
    examples = [e.example for e in entries] + [e.pre_sieve_example for e in entries]
    assert all(any(ex.pairs is pairs for pairs in batched) for ex in examples if ex is not None)


def test_default_pipeline_runs_the_heavy_tagger_then_ner(
    monkeypatch: pytest.MonkeyPatch, inputs: list[Path], tmp_path: Path
):
    """Story 129 AC2: the steps that run before coref at inference (spaCy and embedding come from build_pipeline)."""
    import lang3s.nlp.pipeline.core as core
    from lang3s.nlp.pipeline.heavy_tagger import heavy_tagger_step
    from lang3s.nlp.pipeline.ner import ner_pipeline_step

    real_build = core.build_pipeline
    requested: list[list[Any]] = []

    def fake_build(*args: Any, **kwargs: Any) -> Any:
        steps = kwargs["steps"] if "steps" in kwargs else args[0]
        requested.append(list(steps))
        return real_build(steps=[fake_ner_step])

    monkeypatch.setattr(core, "build_pipeline", fake_build)
    output = tmp_path / "out" / "coref.pt"
    output.parent.mkdir()

    assert _trainer().main(_args(inputs, output, "--epochs", "1", "--dev-fraction", "0.5", "--no-cache")) == 0

    assert requested == [[heavy_tagger_step, ner_pipeline_step]]


def test_default_pipeline_takes_its_steps_from_the_shared_pre_coref_definition(
    monkeypatch: pytest.MonkeyPatch, inputs: list[Path], tmp_path: Path
):
    """Story 139 AC1: the default pipeline is ``build_pipeline(steps=pre_coref_steps())`` from ``lang3s.nlp``."""
    import lang3s.nlp.pipeline.core as core

    def sentinel_ner_step(docs: list[PipelineDocument], tasks: Iterable[str] | None = None) -> None:
        fake_ner_step(docs, tasks)

    shared_calls: list[int] = []

    def fake_pre_coref_steps() -> list[Any]:
        shared_calls.append(1)
        return [sentinel_ner_step]

    real_build = core.build_pipeline
    requested: list[list[Any]] = []

    def fake_build(*args: Any, **kwargs: Any) -> Any:
        steps = kwargs["steps"] if "steps" in kwargs else args[0]
        requested.append(list(steps))
        return real_build(steps=list(steps))

    monkeypatch.setattr(core, "pre_coref_steps", fake_pre_coref_steps, raising=False)
    monkeypatch.setattr(core, "build_pipeline", fake_build)
    output = tmp_path / "out" / "coref.pt"
    output.parent.mkdir()

    assert _trainer().main(_args(inputs, output, "--epochs", "1", "--dev-fraction", "0.5", "--no-cache")) == 0

    assert shared_calls, "the trainer's default pipeline did not call lang3s.nlp.pipeline.core.pre_coref_steps()"
    assert requested == [[sentinel_ner_step]]


# --------------------------------------------------------------------------------------------------------------------
# AC4/AC5 (story 130): the trained version-2 checkpoint loads through HybridCorefPipeline.load() from the default
# models_dir path
# --------------------------------------------------------------------------------------------------------------------


def test_trained_checkpoint_round_trips_through_hybrid_load(
    train: Callable[..., Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline

    monkeypatch.setattr(config, "root_dir", tmp_path / "root")
    config.models_dir.mkdir(parents=True)
    output = train(config.models_dir / "coref.pt")
    saved = _checkpoint(output)["model_state_dict"]

    pipeline = HybridCorefPipeline.load(path=output)

    assert pipeline.ranker is not None
    state = pipeline.ranker.state_dict()
    assert set(state) == set(saved)
    for key, tensor in saved.items():
        assert torch.equal(state[key], tensor), key
    assert pipeline.ranker.embedding_dim == DIM
    assert pipeline.ranker.feature_version == 2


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
    from lang3s.nlp.pipeline.coref.ranker import FastCorefRanker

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
    from lang3s.nlp.pipeline.coref.ranker import FastCorefRanker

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
    from lang3s.nlp.pipeline.coref.ranker import CandidatePairs

    gen = torch.Generator().manual_seed(seed)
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
            # Story 130: proper-noun determiner class, singular, and the head embedding.
            "det_idx": torch.full((len(idx),), 1, dtype=torch.long),
            "number_idx": torch.full((len(idx),), 1, dtype=torch.long),
            "head_emb": heads[idx],
        }

    distances = torch.tensor([min(i - j, 9) for i, j in zip(m_idx, c_idx)], dtype=torch.long)
    return CandidatePairs(
        mention_batch=batch(m_idx), candidate_batch=batch(c_idx), distances=distances, routing=routing
    )


def _example(
    genders: Sequence[int],
    golds: dict[int, Sequence[int]],
    source: str = "fixture",
    seed: int = 0,
    kinds: Sequence[str] | None = None,
) -> Any:
    """A ``TrainingExample`` whose targets are the mentions in ``golds`` (mention index -> gold score positions).

    ``kinds`` gives each target's anaphor kind (story 129), ``"entity"`` for every target by default.
    """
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
        kinds=list(kinds) if kinds is not None else ["entity"] * len(golds),
    )


def _all_scores(model: Any, example: Any, k: int) -> torch.Tensor:
    """Scores of the ``k``-th target, computed straight from the ranker: the anaphor's own no-antecedent score (story
    130: ``no_antecedent_scores`` of the mention batch, at the anaphor's first pair row) first, then its candidates."""
    pairs = example.pairs
    scores = model.batch_predict(pairs.mention_batch, pairs.candidate_batch, pairs.distances)
    indices = example.targets[k][0]
    no_antecedent = model.no_antecedent_scores(pairs.mention_batch)
    return torch.cat([no_antecedent[indices[0]].view(1), scores[indices]])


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
    from lang3s.nlp.pipeline.coref.ranker import MASK_SCORE
    from lang3s.training.coref.train_coref_ranker import is_masked

    scores = torch.tensor([0.0, MASK_SCORE, MASK_SCORE * 2, 1.5])

    assert is_masked(scores, {1}) is True
    assert is_masked(scores, {2}) is True
    assert is_masked(scores, {1, 2}) is True


def test_is_masked_is_false_when_any_gold_position_is_above_mask_score():
    from lang3s.nlp.pipeline.coref.ranker import MASK_SCORE
    from lang3s.training.coref.train_coref_ranker import is_masked

    scores = torch.tensor([0.0, MASK_SCORE, MASK_SCORE + 1.0, -3.0])

    assert is_masked(scores, {2}) is False
    assert is_masked(scores, {3}) is False
    assert is_masked(scores, {1, 3}) is False


def test_is_masked_is_never_true_for_a_dummy_gold_mention():
    from lang3s.nlp.pipeline.coref.ranker import MASK_SCORE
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
    from lang3s.nlp.pipeline.coref.ranker import MASK_SCORE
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


def _run_main(pipeline: Any, inputs: Sequence[Path], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    argv = _args(inputs, output, "--epochs", "1", "--seed", "7", "--dev-fraction", "0.5")
    assert _trainer().main(argv, pipeline=pipeline) == 0


def test_main_logs_the_masked_mention_counts(
    train: Callable[..., Path], tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    with caplog.at_level(logging.INFO):
        output = train(tmp_path / "out" / "coref.pt")

    metrics = _metrics(output)
    train_count, dev_count = metrics["masked_train_mentions"], metrics["masked_dev_mentions"]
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


# --------------------------------------------------------------------------------------------------------------------
# Story 129: per-document examples from the shared builder, gold targets, kinds and gold counts
# --------------------------------------------------------------------------------------------------------------------


def _annotated(pipeline: Any, tmp_path: Path, tagged: str, name: str = "doc") -> tuple[Any, Document]:
    """The corpus document for the inline-tagged ``tagged`` text and its pipeline-annotated ``Document``."""
    from lang3s.core.schema import File

    path = tmp_path / f"{name}.jsonl"
    path.write_text(json.dumps({"generated_text": tagged}) + "\n")
    [coref_doc] = _corpora().read_corpus(path)
    [[document]] = list(pipeline([File(content=coref_doc.text, doc_id=coref_doc.doc_id, metadata={"language": "en"})]))
    return coref_doc, document


def _target_lists(example: Any) -> list[tuple[list[int], list[int], set[int]]]:
    return [(indices.tolist(), gold.tolist(), gold_set) for indices, gold, gold_set in example.targets]


def test_build_document_trains_every_anaphor_toward_its_gold_candidate_or_the_dummy(org_pipeline: Any, tmp_path: Path):
    """Samsung's only candidate (Apple) is another gold cluster: the dummy. The giant's gold antecedent is Apple."""
    coref_doc, document = _annotated(org_pipeline, tmp_path, APPLE_TEXT)

    entry = _trainer().build_document(coref_doc, document)

    example = entry.example
    assert example is not None
    assert example.pairs.routing == {0: [0], 1: [1, 2]}
    assert _target_lists(example) == [([0], [0], {0}), ([1, 2], [1], {1})]
    assert example.pairs.distances.tolist() == [0, 1, 0]
    assert example.source == "jsonl"
    assert example.embedding_dim == DIM


def test_build_document_records_each_anaphors_kind(org_pipeline: Any, tmp_path: Path):
    coref_doc, document = _annotated(org_pipeline, tmp_path, APPLE_TEXT)

    example = _trainer().build_document(coref_doc, document).example

    assert example is not None
    assert example.kinds == ["entity", "nominal"]
    assert len(example.kinds) == len(example.targets) == len(example.gender_idx)


def test_build_document_records_aligned_and_dropped_gold_mentions_per_kind(org_pipeline: Any, tmp_path: Path):
    coref_doc, document = _annotated(org_pipeline, tmp_path, APPLE_TEXT)

    entry = _trainer().build_document(coref_doc, document)

    assert entry.gold_counts == APPLE_GOLD_COUNTS
    assert entry.gold_total == 7
    assert entry.dropped == 3


def test_build_document_trains_an_anaphor_without_an_aligned_gold_mention_toward_the_dummy(
    org_pipeline: Any, tmp_path: Path
):
    """``Samsung`` is no gold mention at all, yet it is an anaphor: it is trained (and evaluated) on the dummy."""
    tagged = '<m c="1">Apple</m> sued Samsung. <m c="1">The tech giant</m> won.'
    coref_doc, document = _annotated(org_pipeline, tmp_path, tagged)

    entry = _trainer().build_document(coref_doc, document)

    example = entry.example
    assert example is not None
    assert _target_lists(example) == [([0], [0], {0}), ([1, 2], [1], {1})]
    assert example.kinds == ["entity", "nominal"]
    assert entry.gold_counts == {
        "entity": {"aligned": 1, "dropped": 0},
        "nominal": {"aligned": 1, "dropped": 0},
        "pronoun": {"aligned": 0, "dropped": 0},
    }


def test_build_document_gold_antecedent_is_any_candidate_cluster_holding_a_gold_cluster_mention(
    org_pipeline: Any, tmp_path: Path
):
    """``Apple sued Samsung. Apple won. The tech giant grew.``: only the second ``Apple`` is gold-linked to the giant,
    but exact match puts both ``Apple`` in one cluster (root 0), so that candidate cluster is gold."""
    tagged = 'Apple sued <m c="2">Samsung</m>. <m c="1">Apple</m> won. <m c="1">The tech giant</m> grew.'
    coref_doc, document = _annotated(org_pipeline, tmp_path, tagged)

    example = _trainer().build_document(coref_doc, document).example

    assert example is not None
    # Samsung (candidate: the Apple cluster) -> dummy; the giant (candidates: Apple cluster, Samsung) -> Apple cluster.
    assert _target_lists(example) == [([0], [0], {0}), ([1, 2], [1], {1})]
    # The giant is adjacent to the second Apple (bucket 0) and has that Apple between it and Samsung (bucket 1).
    assert example.pairs.distances.tolist() == [0, 0, 1]


def test_build_document_without_anaphors_has_no_example_but_counts_gold_mentions(pipeline: Any, tmp_path: Path):
    """``Mary met Tom. Mary thanked Tom.``: the sieves link both names, so nothing is left for the neural pass."""
    tagged = '<m c="1">Mary</m> met <m c="2">Tom</m>. <m c="1">Mary</m> thanked <m c="2">Tom</m>.'
    coref_doc, document = _annotated(pipeline, tmp_path, tagged)

    entry = _trainer().build_document(coref_doc, document)

    assert entry.example is None
    assert entry.gold_counts == {
        "entity": {"aligned": 4, "dropped": 0},
        "nominal": {"aligned": 0, "dropped": 0},
        "pronoun": {"aligned": 0, "dropped": 0},
    }
    assert entry.gold_total == 4
    assert entry.dropped == 0


def test_trainer_and_neural_pass_produce_identical_tensors_for_one_document(
    org_pipeline: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Story 129 AC1: the pass, run with a small in-memory ranker whose dummy always wins, scores exactly the
    trainer's per-document tensors (one ``batch_predict`` call per anaphor, in order)."""
    from lang3s.nlp.pipeline.coref.neural_examples import run_sieve_stage
    from lang3s.nlp.pipeline.coref.ranker import FastCorefRanker
    from lang3s.nlp.pipeline.coref.sieve_mentions import extract_sieve_mentions
    from lang3s.nlp.pipeline.coref.sieve_neural import neural_semantic_pass
    from lang3s.nlp.pipeline.coref.sieve_state import CorefState

    coref_doc, document = _annotated(org_pipeline, tmp_path, APPLE_TEXT)
    example = _trainer().build_document(coref_doc, document).example
    assert example is not None

    torch.manual_seed(0)
    ranker = FastCorefRanker(embedding_dim=DIM, hidden_dim=16, max_distance_bins=10)
    ranker.eval()
    # Story 130: the pass compares against each anaphor's own no-antecedent score; make it always win.
    monkeypatch.setattr(ranker, "no_antecedent_scores", lambda m: torch.full((m["emb"].shape[0],), 1e9))
    real_predict = ranker.batch_predict
    calls: list[tuple[dict[str, torch.Tensor], dict[str, torch.Tensor], torch.Tensor]] = []

    def spy(m_dict: dict[str, torch.Tensor], c_dict: dict[str, torch.Tensor], distances: torch.Tensor) -> Any:
        calls.append(
            ({k: v.clone() for k, v in m_dict.items()}, {k: v.clone() for k, v in c_dict.items()}, distances.clone())
        )
        return real_predict(m_dict, c_dict, distances)

    monkeypatch.setattr(ranker, "batch_predict", spy)
    state = CorefState(extract_sieve_mentions(document), language_code=document.language)
    run_sieve_stage(state, document)

    neural_semantic_pass(state, document, ranker)

    assert len(calls) == len(example.targets) == 2
    pairs = example.pairs
    for batch_index, trainer_batch in ((0, pairs.mention_batch), (1, pairs.candidate_batch)):
        assert set(trainer_batch) == {"emb", "pos_idx", "ner_idx", "gender_idx", "det_idx", "number_idx", "head_emb"}
        for key, tensor in trainer_batch.items():
            passed = torch.cat([call[batch_index][key] for call in calls])
            assert passed.dtype == tensor.dtype, key
            assert torch.equal(passed, tensor), key
    passed_distances = torch.cat([call[2] for call in calls])
    assert passed_distances.dtype == pairs.distances.dtype
    assert torch.equal(passed_distances, pairs.distances)
    for k, (m_dict, _, _) in enumerate(calls):
        assert m_dict["emb"].shape[0] == len(pairs.routing[k])


# --------------------------------------------------------------------------------------------------------------------
# Story 129 AC3: dev accuracy per anaphor kind and gold mention counts per kind
# --------------------------------------------------------------------------------------------------------------------


def test_evaluate_reports_dev_accuracy_per_anaphor_kind():
    from lang3s.training.coref.train_coref_ranker import evaluate

    model = _ranker()
    # Masked (never a hit) nominal anaphor; an easy entity anaphor whose dummy gold always wins.
    nominal_miss = _example([NEUT, MASC], {1: [1]}, seed=1, kinds=["nominal"])
    entity_hit = _example([MASC, NEUT], {1: [0]}, seed=2, kinds=["entity"])

    metrics = evaluate(model, [nominal_miss, entity_hit])

    assert metrics["dev_accuracy_by_kind"] == {"entity": 1.0, "nominal": 0.0}
    assert metrics["dev_accuracy"] == pytest.approx(0.5)


def test_evaluate_reports_only_the_kinds_it_saw():
    from lang3s.training.coref.train_coref_ranker import evaluate

    metrics = evaluate(_ranker(), [_example([MASC, NEUT], {1: [0]}, kinds=["entity"])])

    assert metrics["dev_accuracy_by_kind"] == {"entity": 1.0}


def test_evaluate_splits_kinds_within_one_document():
    from lang3s.training.coref.train_coref_ranker import evaluate

    # Mention 1 (Neut) has only the masked Masc mention 0 as its gold antecedent: always a miss. Mention 3's gold is
    # the dummy; whether it is a hit depends on the model, so only the nominal accuracy is fixed.
    example = _example([MASC, NEUT, NEUT, NEUT], {1: [1], 3: [0]}, seed=3, kinds=["nominal", "entity"])

    metrics = evaluate(_ranker(), [example])

    assert set(metrics["dev_accuracy_by_kind"]) == {"entity", "nominal"}
    assert metrics["dev_accuracy_by_kind"]["nominal"] == 0.0


def test_evaluate_without_examples_reports_no_kinds():
    from lang3s.training.coref.train_coref_ranker import evaluate

    assert evaluate(_ranker(), [])["dev_accuracy_by_kind"] == {}


def test_metrics_json_reports_accuracy_per_kind_and_gold_mentions_per_kind(org_pipeline: Any, tmp_path: Path):
    corpus = tmp_path / "apple.jsonl"
    corpus.write_text("".join(json.dumps({"generated_text": APPLE_TEXT}) + "\n" for _ in range(4)))
    output = tmp_path / "out" / "coref.pt"

    _run_main(org_pipeline, [corpus], output)

    metrics = _metrics(output)
    by_kind = metrics["dev_accuracy_by_kind"]
    assert set(by_kind) == {"entity", "nominal"}
    assert all(isinstance(v, float) and 0.0 <= v <= 1.0 for v in by_kind.values())
    # Summed over all four documents (train and dev).
    assert metrics["gold_mentions"] == {
        kind: {key: 4 * n for key, n in counts.items()} for kind, counts in APPLE_GOLD_COUNTS.items()
    }
    assert isinstance(metrics["dev_accuracy"], float)


def test_metrics_json_for_the_standard_fixture_has_the_nominal_split(train: Callable[..., Path], tmp_path: Path):
    """Every JSONL anaphor is the nominal "The city"; every gold mention of the fixture aligns."""
    metrics = _metrics(train(tmp_path / "out" / "coref.pt"))

    assert set(metrics["dev_accuracy_by_kind"]) == {"nominal"}
    gold = metrics["gold_mentions"]
    assert set(gold) == {"entity", "nominal", "pronoun"}
    assert all(set(counts) == {"aligned", "dropped"} for counts in gold.values())
    assert all(type(n) is int for counts in gold.values() for n in counts.values())
    assert gold["nominal"] == {"aligned": len(PAIRS), "dropped": 0}
    assert sum(counts["dropped"] for counts in gold.values()) == 0


# --------------------------------------------------------------------------------------------------------------------
# Story 130 AC4 / AC5: per-anaphor no-antecedent scores in the trainer, and the version-2 checkpoint
# --------------------------------------------------------------------------------------------------------------------


def _per_row(values: Sequence[float]) -> Callable[[dict[str, torch.Tensor]], torch.Tensor]:
    """A ``no_antecedent_scores`` stand-in returning ``values`` (one per mention-batch row)."""

    def scores(m_dict: dict[str, torch.Tensor]) -> torch.Tensor:
        assert m_dict["emb"].shape[0] == len(values)
        return torch.tensor(list(values))

    return scores


def test_mention_losses_put_each_anaphors_own_no_antecedent_score_first(monkeypatch: pytest.MonkeyPatch):
    from lang3s.training.coref.train_coref_ranker import mention_losses

    model = _no_dropout(_ranker())
    # Mention 1 (Bob) has pair row 0 and gold dummy; mention 2 (Tom) has pair rows 1 and 2 and gold Bob.
    example = _example(GENDERS, {1: [0], 2: [2]})
    assert [t[0].tolist() for t in example.targets] == [[0], [1, 2]]
    monkeypatch.setattr(model, "no_antecedent_scores", _per_row([3.0, -2.0, -2.0]))
    with torch.no_grad():
        scores = model.batch_predict(
            example.pairs.mention_batch, example.pairs.candidate_batch, example.pairs.distances
        )
    expected = []
    for own, (indices, gold, _) in zip((3.0, -2.0), example.targets):
        all_scores = torch.cat([torch.tensor([own]), scores[indices]])
        expected.append(-torch.logsumexp(torch.log_softmax(all_scores, dim=0)[gold], dim=0))

    with torch.no_grad():
        losses, masked = mention_losses(model, example)

    assert masked == 0
    assert len(losses) == 2
    for got, want in zip(losses, expected):
        assert torch.allclose(got, want, atol=1e-5)


def test_mention_losses_do_not_use_the_global_dummy_score(monkeypatch: pytest.MonkeyPatch):
    from lang3s.training.coref.train_coref_ranker import mention_losses

    model = _no_dropout(_ranker())
    example = _example(GENDERS, {1: [0], 2: [2]})
    monkeypatch.setattr(model, "no_antecedent_scores", _per_row([1.0, 1.0, 1.0]))
    with torch.no_grad():
        before, _ = mention_losses(model, example)
        if hasattr(model, "dummy_score"):
            model.dummy_score.fill_(50.0)
        after, _ = mention_losses(model, example)

    for a, b in zip(before, after):
        assert torch.equal(a, b)


@pytest.mark.parametrize(("own", "accuracy"), [(1e6, 0.0), (-1e6, 1.0)])
def test_evaluate_compares_candidates_with_each_anaphors_own_no_antecedent_score(
    monkeypatch: pytest.MonkeyPatch, own: float, accuracy: float
):
    """Tom's gold is Bob (position 2): a huge own no-antecedent score always wins, a tiny one never does, whatever the
    global ``dummy_score`` says."""
    from lang3s.training.coref.train_coref_ranker import evaluate

    model = _ranker()
    example = _example(GENDERS, UNMASKED)
    monkeypatch.setattr(model, "no_antecedent_scores", _per_row([own] * 3))
    if hasattr(model, "dummy_score"):
        with torch.no_grad():
            model.dummy_score.fill_(-own)

    metrics = evaluate(model, [example])

    assert metrics["dev_accuracy"] == accuracy


def test_count_masked_is_unaffected_by_the_no_antecedent_score(monkeypatch: pytest.MonkeyPatch):
    from lang3s.training.coref.train_coref_ranker import count_masked

    model = _ranker()
    examples = [_example(GENDERS, FULLY_MASKED, seed=1), _example(GENDERS, UNMASKED, seed=2)]
    monkeypatch.setattr(model, "no_antecedent_scores", _per_row([-1e6] * 3))

    assert count_masked(model, examples) == 1


def test_train_ranker_trains_the_per_anaphor_no_antecedent_scorer():
    from lang3s.training.coref.train_coref_ranker import train_ranker

    model = _no_dropout(_ranker())
    examples = [_example(GENDERS, {1: [0], 2: [2]}, seed=i) for i in range(4)]
    batch = examples[0].pairs.mention_batch
    with torch.no_grad():
        before = model.no_antecedent_scores(batch).clone()

    train_ranker(model, examples, 3, random.Random(0))

    model.eval()
    with torch.no_grad():
        after = model.no_antecedent_scores(batch)
    assert after.shape == before.shape == (3,)
    assert not torch.equal(after, before)


def test_trainer_builds_a_version_2_ranker_that_hybrid_load_reads_back(train: Callable[..., Path], tmp_path: Path):
    from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline

    output = train(tmp_path / "out" / "coref.pt")
    checkpoint = _checkpoint(output)

    pipeline = HybridCorefPipeline.load(path=output)

    assert pipeline.ranker is not None
    assert pipeline.ranker.feature_version == 2
    loaded = pipeline.ranker.state_dict()
    assert set(loaded) == set(checkpoint["model_state_dict"])
    for key, tensor in checkpoint["model_state_dict"].items():
        assert torch.equal(loaded[key], tensor), key


# --------------------------------------------------------------------------------------------------------------------
# Story 135 (AC4, AC5): training reads the ranker names from the public ``lang3s.nlp.pipeline.coref.ranker`` module,
# and the trainer's docstring names ``load_ranker`` as the reader of its checkpoint keys
# --------------------------------------------------------------------------------------------------------------------

RANKER_MODULE = "lang3s.nlp.pipeline.coref.ranker"
RANKER_NAMES = frozenset(
    {
        "FastCorefRanker",
        "create_coref_mention",
        "MASK_SCORE",
        "GENDER_ANIMACY_MAP",
        "is_ranker_mention",
        "candidate_start",
        "CandidatePairs",
        "build_candidate_pairs",
        "load_ranker",
    }
)


def _imported_names(module_name: str) -> dict[str, set[str]]:
    """Map each ``from <module> import ...`` source module of ``module_name``'s file to the names it imports."""
    import ast
    import importlib

    source = Path(importlib.import_module(module_name).__file__ or "").read_text(encoding="utf-8")
    imports: dict[str, set[str]] = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            imports.setdefault(node.module, set()).update(alias.name for alias in node.names)
    return imports


@pytest.mark.parametrize(
    ("module_name", "expected"),
    [
        ("lang3s.training.coref.train_coref_ranker", {"FastCorefRanker", "MASK_SCORE"}),
        ("lang3s.training.coref.feature_cache", {"CandidatePairs"}),
    ],
)
def test_training_imports_the_ranker_names_from_the_ranker_module(module_name: str, expected: set[str]):
    imports = _imported_names(module_name)

    assert expected <= imports.get(RANKER_MODULE, set())
    elsewhere = {module: names & RANKER_NAMES for module, names in imports.items() if module != RANKER_MODULE}
    assert {module: names for module, names in elsewhere.items() if names} == {}


@pytest.mark.parametrize(
    ("module_name", "names"),
    [
        ("lang3s.training.coref.train_coref_ranker", ("FastCorefRanker", "MASK_SCORE")),
        ("lang3s.training.coref.feature_cache", ("CandidatePairs",)),
    ],
)
def test_training_uses_the_ranker_module_objects(module_name: str, names: tuple[str, ...]):
    import importlib

    module = importlib.import_module(module_name)
    ranker = importlib.import_module(RANKER_MODULE)

    for name in names:
        assert getattr(module, name) is getattr(ranker, name), name


def test_trainer_docstring_names_load_ranker_as_the_checkpoint_reader():
    doc = _trainer().__doc__ or ""

    assert "load_ranker" in doc
    assert "InDocument" not in doc


# --------------------------------------------------------------------------------------------------------------------
# Story 141 (AC1, AC2, AC3, AC5): link metrics, the dev-calibrated merge threshold and the best-link-F1 epoch
# --------------------------------------------------------------------------------------------------------------------
# Interface under test (approved design):
#
# - ``link_records(model, examples) -> list[LinkRecord]`` (public, in ``train_coref_ranker``) builds one
#   ``lang3s.training.coref.link_metrics.LinkRecord`` per anaphor, in order, from ``_mention_scores`` and
#   ``example.kinds``: ``margin`` is the best candidate score minus the anaphor's own no-antecedent score (the best
#   candidate is the argmax over the candidates, excluding position 0), ``best_is_gold`` is whether the best candidate's
#   position is in the gold set, and ``has_gold_candidate`` is whether the gold set is more than ``{0}``.
# - ``--target-precision`` (float in (0, 1], default 0.8; anything else is rejected by argparse).
# - After each epoch the trainer calls the module-level ``link_records`` on the dev examples, chooses the threshold with
#   ``choose_threshold``, computes link F1 at it (``None`` when the threshold is ``None``) and snapshots the model
#   state. The epoch with the highest link F1 is saved (ties: the earliest). If no epoch has a threshold, the last
#   epoch is saved, ``merge_threshold`` is ``None`` and the reported link metrics are computed at threshold 0.0.
# - ``.metrics.json`` adds ``link_metrics`` (``link_metrics(...)`` at the saved epoch's threshold, or 0.0),
#   ``epochs`` (``[{"epoch": n, "threshold": t | None, "link_f1": f | None}, ...]``), ``saved_epoch``,
#   ``merge_threshold`` and ``target_precision``; the checkpoint adds ``merge_threshold``.
#
# The best-epoch tests replace ``train_coref_ranker.link_records`` with a fake that scripts each epoch's records. The
# fake recognises the model state it is called with, so a recomputation for an already-seen state (for example after
# restoring the best epoch) returns that epoch's records again rather than counting as a new epoch.

LINK_RATE_KEYS = {
    "anaphors",
    "no_antecedent_share",
    "no_antecedent_accuracy",
    "link_precision",
    "link_recall",
    "link_f1",
}


def _link_module() -> Any:
    import lang3s.training.coref.link_metrics as link_metrics

    return link_metrics


def _rec(margin: float, best_is_gold: bool, has_gold_candidate: bool, kind: str = "entity") -> Any:
    return _link_module().LinkRecord(
        margin=margin, best_is_gold=best_is_gold, has_gold_candidate=has_gold_candidate, kind=kind
    )


def _fixed_scores(values: Sequence[float]) -> Callable[..., torch.Tensor]:
    """A ``batch_predict`` stand-in returning ``values`` (one per pair row)."""

    def scores(m_dict: dict[str, torch.Tensor], c_dict: dict[str, torch.Tensor], distances: torch.Tensor) -> Any:
        assert distances.shape[0] == len(values)
        return torch.tensor(list(values))

    return scores


# AC1: link_records -------------------------------------------------------------------------------------------------


def test_link_records_builds_one_record_per_anaphor_from_the_scores(monkeypatch: pytest.MonkeyPatch):
    """Mention 1 (nominal, gold: no antecedent) has one candidate scored 0.1 against its own 0.5; mention 2 (entity,
    gold: Bob at position 2) has candidates -0.3 and 2.0 against its own -0.25."""
    trainer = _trainer()
    model = _ranker()
    example = _example(GENDERS, {1: [0], 2: [2]}, kinds=["nominal", "entity"])
    monkeypatch.setattr(model, "batch_predict", _fixed_scores([0.1, -0.3, 2.0]))
    monkeypatch.setattr(model, "no_antecedent_scores", _per_row([0.5, -0.25, -0.25]))

    records = trainer.link_records(model, [example])

    assert len(records) == 2
    first, second = records
    assert first.margin == pytest.approx(-0.4)
    assert (first.best_is_gold, first.has_gold_candidate, first.kind) == (False, False, "nominal")
    assert second.margin == pytest.approx(2.25)
    assert (second.best_is_gold, second.has_gold_candidate, second.kind) == (True, True, "entity")
    assert all(isinstance(record, _link_module().LinkRecord) for record in records)


def test_link_records_marks_a_best_candidate_outside_the_gold_set(monkeypatch: pytest.MonkeyPatch):
    """Tom's gold is Paris (position 1), but Bob (position 2) scores best."""
    trainer = _trainer()
    model = _ranker()
    example = _example(GENDERS, {2: [1]})
    monkeypatch.setattr(model, "batch_predict", _fixed_scores([0.0, -1.0, 3.0]))
    monkeypatch.setattr(model, "no_antecedent_scores", _per_row([0.0, 1.0, 1.0]))

    [record] = trainer.link_records(model, [example])

    assert record.margin == pytest.approx(2.0)
    assert record.best_is_gold is False
    assert record.has_gold_candidate is True


def test_link_records_keeps_document_and_anaphor_order():
    trainer = _trainer()
    model = _ranker()
    first = _example(GENDERS, {1: [0], 2: [2]}, seed=1, kinds=["nominal", "entity"])
    second = _example([MASC, NEUT], {1: [1]}, seed=2, kinds=["nominal"])

    records = trainer.link_records(model, [first, second])

    assert [r.kind for r in records] == ["nominal", "entity", "nominal"]
    assert [r.has_gold_candidate for r in records] == [False, True, True]
    assert trainer.link_records(model, []) == []


def test_link_records_margin_is_the_best_candidate_minus_the_own_no_antecedent_score():
    """With the real small ranker, each margin matches the scores computed straight from the ranker."""
    trainer = _trainer()
    model = _ranker()
    example = _example([MASC, MASC, MASC, MASC], {2: [1, 2], 3: [0]}, seed=4)

    records = trainer.link_records(model, [example])

    with torch.no_grad():
        for k, record in enumerate(records):
            all_scores = _all_scores(model, example, k)
            best = int(torch.argmax(all_scores[1:]).item()) + 1
            assert record.margin == pytest.approx(float(all_scores[best] - all_scores[0]), abs=1e-5)
            assert record.best_is_gold == (best in example.targets[k][2])


# AC2: --target-precision ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["0", "-0.5", "1.5", "abc"])
def test_target_precision_outside_zero_to_one_is_rejected(
    value: str, inputs: list[Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    with pytest.raises(SystemExit) as exc:
        _trainer().main(_args(inputs, tmp_path / "coref.pt", "--target-precision", value))
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "--target-precision" in err
    assert "unrecognized arguments" not in err
    assert not (tmp_path / "coref.pt").exists()


def test_target_precision_defaults_to_0_8_and_is_recorded(train: Callable[..., Path], tmp_path: Path):
    output = train(tmp_path / "out" / "coref.pt")

    assert _metrics(output)["target_precision"] == pytest.approx(0.8)


@pytest.mark.parametrize("value", [0.5, 1.0])
def test_target_precision_is_read_from_the_flag(train: Callable[..., Path], tmp_path: Path, value: float):
    output = train(tmp_path / "out" / "coref.pt", "--target-precision", str(value))

    assert _metrics(output)["target_precision"] == pytest.approx(value)


def test_help_lists_the_target_precision_flag(capsys: pytest.CaptureFixture[str]):
    with pytest.raises(SystemExit):
        _trainer().main(["--help"])
    assert "--target-precision" in capsys.readouterr().out


# AC1 / AC2 / AC3: the real run's metrics and checkpoint -------------------------------------------------------------


def test_metrics_json_reports_link_metrics_epochs_and_the_saved_epoch(train: Callable[..., Path], tmp_path: Path):
    output = train(tmp_path / "out" / "coref.pt")

    metrics = _metrics(output)
    checkpoint = _checkpoint(output)
    link = metrics["link_metrics"]
    assert set(link) == LINK_RATE_KEYS | {"by_kind"}
    assert set(link["by_kind"]) <= {"entity", "nominal"}
    assert link["by_kind"], "the dev anaphors were split by kind"
    for kind_metrics in link["by_kind"].values():
        assert set(kind_metrics) == LINK_RATE_KEYS
    assert [entry["epoch"] for entry in metrics["epochs"]] == [1, 2]
    assert all(set(entry) == {"epoch", "threshold", "link_f1"} for entry in metrics["epochs"])
    assert metrics["saved_epoch"] in (1, 2)
    assert "merge_threshold" in metrics
    assert checkpoint["merge_threshold"] == metrics["merge_threshold"]
    saved = metrics["epochs"][metrics["saved_epoch"] - 1]
    assert saved["threshold"] == metrics["merge_threshold"]
    # Existing keys stay.
    assert {"dev_accuracy", "dev_accuracy_by_kind", "gold_mentions", "masked_dev_mentions"} <= set(metrics)


def test_the_trainer_evaluates_link_records_on_dev_once_per_epoch_at_least(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    trainer = _trainer()
    calls: list[int] = []
    real = trainer.link_records

    def spy(model: Any, examples: Any) -> Any:
        calls.append(len(examples))
        return real(model, examples)

    monkeypatch.setattr(trainer, "link_records", spy)
    output = tmp_path / "out" / "coref.pt"
    argv = _args(inputs, output, "--epochs", "3", "--seed", "7", "--dev-fraction", "0.5")

    assert trainer.main(argv, pipeline=pipeline) == 0

    assert len(calls) >= 3
    assert all(n > 0 for n in calls), "the dev examples are evaluated"
    assert len(_metrics(output)["epochs"]) == 3


class _ScriptedLinkRecords:
    """A ``link_records`` stand-in returning ``script[k]`` for the ``k``-th distinct model state it sees.

    It snapshots each distinct state, so the test can compare the saved checkpoint with the state after each epoch.
    """

    def __init__(self, script: Sequence[Sequence[Any]]) -> None:
        self.script = [list(records) for records in script]
        self.states: list[dict[str, torch.Tensor]] = []

    def _index(self, state: dict[str, torch.Tensor]) -> int:
        for i, seen in enumerate(self.states):
            if set(seen) == set(state) and all(torch.equal(seen[k], state[k]) for k in seen):
                return i
        self.states.append(state)
        return len(self.states) - 1

    def __call__(self, model: Any, examples: Any) -> list[Any]:
        state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        index = self._index(state)
        assert index < len(self.script), "more distinct model states than scripted epochs"
        return list(self.script[index])


def _train_scripted(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: Sequence[Sequence[Any]]
) -> tuple[Path, _ScriptedLinkRecords]:
    trainer = _trainer()
    fake = _ScriptedLinkRecords(script)
    monkeypatch.setattr(trainer, "link_records", fake)
    output = tmp_path / "out" / "coref.pt"
    output.parent.mkdir(parents=True, exist_ok=True)
    argv = _args(inputs, output, "--epochs", str(len(script)), "--seed", "7", "--dev-fraction", "0.5")
    assert trainer.main(argv, pipeline=pipeline) == 0
    return output, fake


def _assert_state_equals(saved: dict[str, torch.Tensor], expected: dict[str, torch.Tensor]) -> None:
    assert set(saved) == set(expected)
    for key, tensor in expected.items():
        assert torch.equal(saved[key], tensor), key


# Epoch 1: every link is wrong (no threshold). Epoch 2: threshold 0.0, link F1 2/3. Epoch 3: threshold 1.0, F1 0.4.
EPOCH_1 = [(1.0, False, True, "entity"), (0.5, False, False, "nominal"), (-1.0, True, True, "nominal")]
EPOCH_2 = [
    (1.0, True, True, "entity"),
    (1.0, True, True, "nominal"),
    (-1.0, False, True, "entity"),
    (-1.0, False, True),
]
EPOCH_3 = [(2.0, True, True, "entity"), (1.0, False, True, "nominal"), (-1.0, False, True), (-1.0, False, True)]


def _records(rows: Sequence[tuple[Any, ...]]) -> list[Any]:
    return [_rec(*row) for row in rows]


def test_the_epoch_with_the_best_link_f1_is_saved(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    script = [_records(EPOCH_1), _records(EPOCH_2), _records(EPOCH_3)]

    output, fake = _train_scripted(pipeline, inputs, tmp_path, monkeypatch, script)

    metrics = _metrics(output)
    checkpoint = _checkpoint(output)
    assert len(fake.states) == 3, "one distinct model state per epoch"
    assert metrics["saved_epoch"] == 2
    _assert_state_equals(checkpoint["model_state_dict"], fake.states[1])
    assert any(not torch.equal(fake.states[1][k], fake.states[2][k]) for k in fake.states[1]), "epoch 3 trained on"
    assert checkpoint["merge_threshold"] == 0.0
    assert metrics["merge_threshold"] == 0.0


def test_metrics_json_records_each_epochs_threshold_and_link_f1(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    script = [_records(EPOCH_1), _records(EPOCH_2), _records(EPOCH_3)]

    output, _ = _train_scripted(pipeline, inputs, tmp_path, monkeypatch, script)

    epochs = _metrics(output)["epochs"]
    assert [entry["epoch"] for entry in epochs] == [1, 2, 3]
    assert epochs[0]["threshold"] is None
    assert epochs[0]["link_f1"] is None
    assert epochs[1]["threshold"] == pytest.approx(0.0)
    assert epochs[1]["link_f1"] == pytest.approx(2 / 3)
    assert epochs[2]["threshold"] == pytest.approx(1.0)
    assert epochs[2]["link_f1"] == pytest.approx(0.4)


def test_metrics_json_link_metrics_are_the_saved_epochs_at_its_threshold(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    script = [_records(EPOCH_1), _records(EPOCH_2), _records(EPOCH_3)]

    output, _ = _train_scripted(pipeline, inputs, tmp_path, monkeypatch, script)

    reported = _metrics(output)["link_metrics"]
    assert reported == _link_module().link_metrics(_records(EPOCH_2), 0.0)
    assert reported["anaphors"] == 4
    assert reported["link_f1"] == pytest.approx(2 / 3)
    assert reported["by_kind"]["nominal"]["link_precision"] == pytest.approx(1.0)
    assert reported["by_kind"]["entity"]["link_recall"] == pytest.approx(1 / 3)


def test_the_threshold_follows_the_target_precision(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Epoch 3 at target 0.5: threshold 0.0 links two of four (precision 0.5), so it is chosen with link F1 1/3."""
    trainer = _trainer()
    fake = _ScriptedLinkRecords([_records(EPOCH_3)])
    monkeypatch.setattr(trainer, "link_records", fake)
    output = tmp_path / "out" / "coref.pt"
    argv = _args(inputs, output, "--epochs", "1", "--seed", "7", "--dev-fraction", "0.5", "--target-precision", "0.5")

    assert trainer.main(argv, pipeline=pipeline) == 0

    metrics = _metrics(output)
    assert metrics["epochs"] == [{"epoch": 1, "threshold": 0.0, "link_f1": pytest.approx(1 / 3)}]
    assert metrics["merge_threshold"] == 0.0
    assert _checkpoint(output)["merge_threshold"] == 0.0


def test_a_tie_in_link_f1_saves_the_earliest_epoch(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    script = [_records(EPOCH_2), _records(EPOCH_2)]

    output, fake = _train_scripted(pipeline, inputs, tmp_path, monkeypatch, script)

    assert _metrics(output)["saved_epoch"] == 1
    _assert_state_equals(_checkpoint(output)["model_state_dict"], fake.states[0])


def test_without_any_threshold_the_last_epoch_is_saved_with_a_null_merge_threshold(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    script = [_records(EPOCH_1), _records(EPOCH_1)]

    output, fake = _train_scripted(pipeline, inputs, tmp_path, monkeypatch, script)

    metrics = _metrics(output)
    checkpoint = _checkpoint(output)
    assert metrics["saved_epoch"] == 2
    _assert_state_equals(checkpoint["model_state_dict"], fake.states[-1])
    assert "merge_threshold" in checkpoint
    assert checkpoint["merge_threshold"] is None
    assert metrics["merge_threshold"] is None
    assert metrics["epochs"] == [
        {"epoch": 1, "threshold": None, "link_f1": None},
        {"epoch": 2, "threshold": None, "link_f1": None},
    ]
    # Reported at threshold 0.0: the links at 1.0 and 0.5 are both wrong.
    assert metrics["link_metrics"] == _link_module().link_metrics(_records(EPOCH_1), 0.0)
    assert metrics["link_metrics"]["link_precision"] == 0.0


def test_a_null_merge_threshold_checkpoint_drops_the_neural_stage_on_hybrid_load(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """AC3 / AC4 end to end: the trainer's ``null`` threshold reaches ``HybridCorefPipeline.load``."""
    from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline

    output, _ = _train_scripted(pipeline, inputs, tmp_path, monkeypatch, [_records(EPOCH_1)])

    loaded = HybridCorefPipeline.load(path=output)

    assert "neural" not in loaded.stages


def test_a_calibrated_checkpoint_loads_its_merge_threshold_into_the_ranker(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from lang3s.nlp.pipeline.coref.ranker import load_ranker

    output, _ = _train_scripted(pipeline, inputs, tmp_path, monkeypatch, [_records(EPOCH_3)])

    ranker = load_ranker(output, "cpu")

    assert ranker is not None
    assert ranker.merge_threshold == pytest.approx(1.0)


# Story 141 Phase 5 edge cases -----------------------------------------------------------------------------------------
# Interface under test:
#
# - A thresholded epoch followed by a threshold-less epoch keeps the thresholded one: ``saved_epoch``, the checkpoint
#   weights, ``merge_threshold`` and the reported ``link_metrics`` all come from epoch 1; ``epochs`` still records
#   epoch 2 with a ``None`` threshold and link F1.
# - When the split leaves no dev examples, ``main`` logs a WARNING on the ``train_coref_ranker`` logger that names the
#   dev split and says there are no dev examples (or that the merge threshold cannot be calibrated), still trains and
#   writes its outputs (exit 0), and records ``merge_threshold`` as ``None``.


def test_a_thresholded_epoch_beats_a_later_epoch_without_a_threshold(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    script = [_records(EPOCH_2), _records(EPOCH_1)]

    output, fake = _train_scripted(pipeline, inputs, tmp_path, monkeypatch, script)

    metrics = _metrics(output)
    checkpoint = _checkpoint(output)
    assert len(fake.states) == 2, "one distinct model state per epoch"
    assert metrics["saved_epoch"] == 1
    assert metrics["merge_threshold"] == 0.0
    assert checkpoint["merge_threshold"] == 0.0
    _assert_state_equals(checkpoint["model_state_dict"], fake.states[0])
    assert any(not torch.equal(fake.states[0][k], fake.states[1][k]) for k in fake.states[0]), "epoch 2 trained on"
    assert metrics["link_metrics"] == _link_module().link_metrics(_records(EPOCH_2), 0.0)
    assert metrics["epochs"] == [
        {"epoch": 1, "threshold": 0.0, "link_f1": pytest.approx(2 / 3)},
        {"epoch": 2, "threshold": None, "link_f1": None},
    ]


def test_without_dev_examples_the_trainer_warns_and_writes_a_null_merge_threshold(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    trainer = _trainer()
    monkeypatch.setattr(trainer, "split_documents", lambda documents, fraction, seed: (list(documents), []))
    output = tmp_path / "out" / "coref.pt"
    output.parent.mkdir(parents=True, exist_ok=True)
    argv = _args(inputs, output, "--epochs", "1", "--seed", "7", "--dev-fraction", "0.5")

    with caplog.at_level(logging.INFO, logger=MODULE):
        assert trainer.main(argv, pipeline=pipeline) == 0

    warnings = [
        record.getMessage().lower()
        for record in caplog.records
        if record.name == MODULE and record.levelno == logging.WARNING
    ]
    assert any("dev" in message and ("no dev" in message or "calibrat" in message) for message in warnings), [
        (r.levelname, r.getMessage()) for r in caplog.records
    ]
    assert output.exists()
    assert _metrics(output)["merge_threshold"] is None
    assert _checkpoint(output)["merge_threshold"] is None


# --------------------------------------------------------------------------------------------------------------------
# Story 142 (AC1-AC4, AC6): train on every nominal anaphor (pre-sieve and post-sieve), with a tunable class weight
# --------------------------------------------------------------------------------------------------------------------
# Interface under test (approved design):
#
# - ``CachedDocument`` gains ``pre_sieve_example: TrainingExample | None`` (after ``example``, which stays the
#   post-sieve example).
# - ``build_document(coref_doc, document)`` builds ``example`` from the post-sieve state (``run_sieve_stage``, as
#   before) and ``pre_sieve_example`` from a fresh ``CorefState`` over the same mentions with no sieve run (every
#   mention its own cluster). Both go through the module-level ``iter_anaphor_examples`` (same ``max_antecedents`` and
#   ``max_distance_bins``) and ``batch_anaphor_examples``; gold targets are computed the same way (candidate clusters
#   holding a mention aligned to the anaphor's gold cluster, else position 0).
# - ``train_ranker`` receives the post-sieve and pre-sieve examples of the training documents as separate entries.
#   Dev evaluation (``link_records``, ``evaluate``, the epoch selection and threshold calibration) sees only the
#   post-sieve dev ``example``s. ``masked_train_mentions`` counts over both kinds of training example.
# - ``mention_losses(model, example, no_antecedent_weight=1.0)``, ``document_loss(..., no_antecedent_weight=1.0)`` and
#   ``train_ranker(..., no_antecedent_weight=1.0)``: ``W`` multiplies each mention loss whose gold set is ``{0}``.
# - ``--no-antecedent-weight W`` (float > 0, default 1.0) is forwarded to ``train_ranker``; ``.metrics.json`` adds
#   ``no_antecedent_weight`` and ``training_anaphors``:
#   ``{"pre_sieve": {"anaphors": n, "with_gold_antecedent": m}, "post_sieve": {...}}`` over the training examples
#   (a gold antecedent is a gold set other than ``{0}``).

# Apple 0 (entity), Samsung 1 (entity), Apple 2 (entity), The tech giant 3 (nominal). Exact string match merges the two
# Apple mentions, so post-sieve the second Apple is no anaphor; pre-sieve it is, with the first Apple as gold.
REPEAT_TEXT = '<m c="1">Apple</m> sued <m c="2">Samsung</m>. <m c="1">Apple</m> won. <m c="1">The tech giant</m> grew.'


def _singletons(state: Any) -> bool:
    return all(len(cluster.mentions) == 1 for cluster in state.clusters())


@dataclass
class _BuiltCall:
    state: Any
    kwargs: dict[str, Any]
    singletons: bool
    examples: list[Any]


def _spy_builder(monkeypatch: pytest.MonkeyPatch) -> list[_BuiltCall]:
    """Replace the trainer's ``iter_anaphor_examples`` with a spy that records each call and the examples it yields."""
    from lang3s.nlp.pipeline.coref.neural_examples import iter_anaphor_examples

    calls: list[_BuiltCall] = []

    def spy(state: Any, *args: Any, **kwargs: Any) -> Iterator[Any]:
        singletons = _singletons(state)
        examples = list(iter_anaphor_examples(state, *args, **kwargs))
        calls.append(_BuiltCall(state=state, kwargs=kwargs, singletons=singletons, examples=examples))
        return iter(examples)

    monkeypatch.setattr(_trainer(), "iter_anaphor_examples", spy)
    return calls


def _pre_and_post(calls: Sequence[_BuiltCall]) -> tuple[_BuiltCall, _BuiltCall]:
    assert len(calls) == 2, "one pre-sieve and one post-sieve call per document"
    pre = [call for call in calls if call.singletons]
    post = [call for call in calls if not call.singletons]
    assert len(pre) == 1 and len(post) == 1, [call.singletons for call in calls]
    return pre[0], post[0]


def _with_gold(example: Any) -> int:
    return sum(1 for _, _, gold_set in example.targets if gold_set != {0})


# AC1: build_document builds a pre-sieve and a post-sieve example ---------------------------------------------------


def test_build_document_runs_the_shared_builder_on_a_pre_sieve_and_a_post_sieve_state(
    org_pipeline: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from lang3s.nlp.pipeline.coref.neural_examples import run_sieve_stage
    from lang3s.nlp.pipeline.coref.sieve_state import CorefState

    trainer = _trainer()
    coref_doc, document = _annotated(org_pipeline, tmp_path, REPEAT_TEXT)
    calls = _spy_builder(monkeypatch)
    sieved: list[Any] = []

    def spy_sieve(state: Any, doc: Document) -> None:
        sieved.append(state)
        run_sieve_stage(state, doc)

    monkeypatch.setattr(trainer, "run_sieve_stage", spy_sieve)

    trainer.build_document(coref_doc, document)

    pre, post = _pre_and_post(calls)
    assert isinstance(pre.state, CorefState) and isinstance(post.state, CorefState)
    assert pre.state is not post.state
    assert sieved == [post.state], "only the post-sieve state runs the sieves"
    assert [(m.start, m.end, m.text) for m in pre.state.mentions] == [
        (m.start, m.end, m.text) for m in post.state.mentions
    ]
    assert len(pre.state.clusters()) == len(pre.state.mentions)
    for call in (pre, post):
        assert call.kwargs.get("max_antecedents", 50) == 50
        assert call.kwargs.get("max_distance_bins", 10) == 10


def test_build_document_keeps_the_post_sieve_example_unchanged(org_pipeline: Any, tmp_path: Path):
    """The post-sieve example is the one the neural pass scores, exactly as before story 142."""
    coref_doc, document = _annotated(org_pipeline, tmp_path, REPEAT_TEXT)

    entry = _trainer().build_document(coref_doc, document)

    assert entry.example is not None
    assert _target_lists(entry.example) == [([0], [0], {0}), ([1, 2], [1], {1})]
    assert entry.example.kinds == ["entity", "nominal"]


def test_a_mention_the_sieves_merged_is_a_pre_sieve_anaphor_with_a_gold_antecedent(
    org_pipeline: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """AC6: the second Apple is merged by exact string match, so it is no post-sieve anaphor; pre-sieve it is one, and
    its gold antecedent is the first Apple."""
    coref_doc, document = _annotated(org_pipeline, tmp_path, REPEAT_TEXT)
    calls = _spy_builder(monkeypatch)

    entry = _trainer().build_document(coref_doc, document)

    pre, post = _pre_and_post(calls)
    apples = [m.index for m in pre.state.mentions if m.text == "Apple"]
    assert len(apples) == 2
    first_apple, second_apple = apples
    assert second_apple not in [ex.anaphor.index for ex in post.examples]
    pre_anaphors = [ex.anaphor.index for ex in pre.examples]
    assert second_apple in pre_anaphors

    example = entry.pre_sieve_example
    assert example is not None
    assert len(example.targets) == len(pre.examples) == len(example.kinds) == len(example.gender_idx)
    k = pre_anaphors.index(second_apple)
    roots = pre.examples[k].roots
    assert first_apple in roots
    _, gold, gold_set = example.targets[k]
    assert gold_set == {roots.index(first_apple) + 1}
    assert gold.tolist() == [roots.index(first_apple) + 1]
    assert example.kinds[k] == "entity"


def test_pre_sieve_gold_targets_are_built_like_post_sieve_ones(
    org_pipeline: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Pre-sieve: Samsung has no gold candidate (dummy); the giant's gold candidates are both Apple mentions."""
    coref_doc, document = _annotated(org_pipeline, tmp_path, REPEAT_TEXT)
    calls = _spy_builder(monkeypatch)

    entry = _trainer().build_document(coref_doc, document)

    pre, _ = _pre_and_post(calls)
    example = entry.pre_sieve_example
    assert example is not None
    by_text = {ex.anaphor.text: (k, ex) for k, ex in enumerate(pre.examples)}
    apples = {m.index for m in pre.state.mentions if m.text == "Apple"}

    k, samsung = by_text["Samsung"]
    assert example.targets[k][2] == {0}
    k, giant = by_text["The tech giant"]
    assert example.targets[k][2] == {position + 1 for position, root in enumerate(giant.roots) if root in apples}
    assert len(example.targets[k][2]) == 2
    assert example.kinds[k] == "nominal"
    assert example.source == "jsonl"
    assert example.embedding_dim == DIM
    for k, (indices, _, _) in enumerate(example.targets):
        assert indices.tolist() == example.pairs.routing[k]


def test_a_document_the_sieves_fully_resolve_still_has_a_pre_sieve_example(pipeline: Any, tmp_path: Path):
    """``Mary met Tom. Mary thanked Tom.``: nothing is left post-sieve, but the repeated names are pre-sieve anaphors
    linked to their first mention."""
    tagged = '<m c="1">Mary</m> met <m c="2">Tom</m>. <m c="1">Mary</m> thanked <m c="2">Tom</m>.'
    coref_doc, document = _annotated(pipeline, tmp_path, tagged)

    entry = _trainer().build_document(coref_doc, document)

    assert entry.example is None
    assert entry.pre_sieve_example is not None
    assert _with_gold(entry.pre_sieve_example) >= 1
    assert entry.gold_total == 4


def test_a_document_without_candidates_has_neither_example(pipeline: Any, tmp_path: Path):
    coref_doc, document = _annotated(pipeline, tmp_path, '<m c="1">Mary</m> smiled.')

    entry = _trainer().build_document(coref_doc, document)

    assert entry.example is None
    assert entry.pre_sieve_example is None


# AC3 / AC6: the no-antecedent weight scales only the no-antecedent losses -----------------------------------------

# Mentions 0, 1, 2 are all Masc (nothing masked). Mention 1's gold is no antecedent; mention 2's gold is mention 1.
WEIGHT_GENDERS = [MASC, MASC, MASC]
WEIGHT_GOLDS = {1: [0], 2: [2]}


@pytest.mark.parametrize("weight", [3.0, 0.5])
def test_no_antecedent_weight_scales_only_the_no_antecedent_losses(weight: float):
    from lang3s.training.coref.train_coref_ranker import mention_losses

    model = _no_dropout(_ranker())
    example = _example(WEIGHT_GENDERS, WEIGHT_GOLDS, kinds=["nominal", "entity"])

    base, base_masked = mention_losses(model, example, no_antecedent_weight=1.0)
    weighted, masked = mention_losses(model, example, no_antecedent_weight=weight)

    assert base_masked == masked == 0
    assert len(base) == len(weighted) == 2
    assert float(base[0]) > 0.0
    assert torch.allclose(weighted[0], weight * base[0])
    assert torch.allclose(weighted[1], base[1])
    assert torch.allclose(base[0], _expected_loss(model, example, 0))
    assert torch.allclose(base[1], _expected_loss(model, example, 1))


def test_no_antecedent_weight_defaults_to_one():
    from lang3s.training.coref.train_coref_ranker import mention_losses

    model = _no_dropout(_ranker())
    example = _example(WEIGHT_GENDERS, WEIGHT_GOLDS)

    default, _ = mention_losses(model, example)
    explicit, _ = mention_losses(model, example, no_antecedent_weight=1.0)

    assert len(default) == len(explicit) == 2
    for a, b in zip(default, explicit):
        assert torch.allclose(a, b)


def test_no_antecedent_weight_leaves_masked_mentions_excluded():
    from lang3s.training.coref.train_coref_ranker import mention_losses

    model = _no_dropout(_ranker())
    # Bob (1) -> Paris only: masked. Tom (2): no antecedent.
    example = _example(GENDERS, {**FULLY_MASKED, 2: [0]})

    base, base_masked = mention_losses(model, example)
    weighted, masked = mention_losses(model, example, no_antecedent_weight=2.0)

    assert base_masked == masked == 1
    assert len(base) == len(weighted) == 1
    assert torch.allclose(weighted[0], 2.0 * base[0])


def test_document_loss_is_the_mean_of_the_weighted_mention_losses():
    from lang3s.training.coref.train_coref_ranker import document_loss

    model = _no_dropout(_ranker())
    example = _example(WEIGHT_GENDERS, WEIGHT_GOLDS)
    no_antecedent = _expected_loss(model, example, 0)
    linked = _expected_loss(model, example, 1)

    loss = document_loss(model, example, no_antecedent_weight=3.0)
    default = document_loss(model, example)

    assert loss is not None and default is not None
    assert torch.allclose(loss, (3.0 * no_antecedent + linked) / 2)
    assert torch.allclose(default, (no_antecedent + linked) / 2)


def _spy_mention_losses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    trainer = _trainer()
    real = trainer.mention_losses
    weights: list[float] = []

    def spy(model: Any, example: Any, *args: Any, **kwargs: Any) -> Any:
        weights.append(kwargs.get("no_antecedent_weight", args[0] if args else 1.0))
        return real(model, example, *args, **kwargs)

    monkeypatch.setattr(trainer, "mention_losses", spy)
    return weights


def test_train_ranker_forwards_the_no_antecedent_weight(monkeypatch: pytest.MonkeyPatch):
    trainer = _trainer()
    weights = _spy_mention_losses(monkeypatch)
    examples = [_example(WEIGHT_GENDERS, WEIGHT_GOLDS, seed=1), _example(WEIGHT_GENDERS, UNMASKED, seed=2)]

    trainer.train_ranker(_ranker(), examples, 2, random.Random(0), no_antecedent_weight=2.5)

    assert len(weights) == 4
    assert all(w == pytest.approx(2.5) for w in weights)


def test_train_ranker_uses_weight_one_by_default(monkeypatch: pytest.MonkeyPatch):
    trainer = _trainer()
    weights = _spy_mention_losses(monkeypatch)

    trainer.train_ranker(_ranker(), [_example(WEIGHT_GENDERS, WEIGHT_GOLDS)], 1, random.Random(0))

    assert weights == [pytest.approx(1.0)]


def test_the_no_antecedent_weight_changes_the_training_step():
    """With W != 1 the same document moves the weights differently than with W = 1."""
    trainer = _trainer()
    example = _example(WEIGHT_GENDERS, WEIGHT_GOLDS)
    one = _no_dropout(_ranker())
    five = _no_dropout(_ranker())

    trainer.train_ranker(one, [example], 1, random.Random(0), no_antecedent_weight=1.0)
    trainer.train_ranker(five, [example], 1, random.Random(0), no_antecedent_weight=5.0)

    assert any(not torch.equal(a, b) for a, b in zip(one.state_dict().values(), five.state_dict().values()))


# AC3: --no-antecedent-weight ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["0", "-1", "abc"])
def test_no_antecedent_weight_must_be_a_positive_number(
    value: str, inputs: list[Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    with pytest.raises(SystemExit) as exc:
        _trainer().main(_args(inputs, tmp_path / "coref.pt", "--no-antecedent-weight", value))
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "--no-antecedent-weight" in err
    assert "unrecognized arguments" not in err
    assert not (tmp_path / "coref.pt").exists()


def test_help_lists_the_no_antecedent_weight_flag(capsys: pytest.CaptureFixture[str]):
    with pytest.raises(SystemExit):
        _trainer().main(["--help"])
    assert "--no-antecedent-weight" in capsys.readouterr().out


def test_no_antecedent_weight_defaults_to_one_and_is_recorded(train: Callable[..., Path], tmp_path: Path):
    output = train(tmp_path / "out" / "coref.pt", "--no-cache")

    assert _metrics(output)["no_antecedent_weight"] == pytest.approx(1.0)


# AC1-AC4 end to end: what main trains on, evaluates on and reports -------------------------------------------------


@dataclass
class _Run:
    output: Path
    entries: dict[str, Any]
    train_ids: list[str]
    dev_ids: list[str]
    train_ranker_calls: list[tuple[list[Any], dict[str, Any]]]
    link_calls: list[list[Any]]
    evaluate_calls: list[list[Any]]
    count_masked_calls: list[list[Any]]

    def train_examples(self, field: str) -> list[Any]:
        return [ex for doc_id in self.train_ids if (ex := getattr(self.entries[doc_id], field)) is not None]

    def dev_examples(self, field: str) -> list[Any]:
        return [ex for doc_id in self.dev_ids if (ex := getattr(self.entries[doc_id], field)) is not None]


def _spied_run(
    pipeline: Any, inputs: Sequence[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *extra: str
) -> _Run:
    trainer = _trainer()
    run = _Run(tmp_path / "out" / "coref.pt", {}, [], [], [], [], [], [])
    real_split, real_build = trainer.split_documents, trainer.build_document
    real_train, real_link = trainer.train_ranker, trainer.link_records
    real_evaluate, real_count = trainer.evaluate, trainer.count_masked

    def spy_split(documents: Any, fraction: float, seed: int) -> Any:
        train_docs, dev_docs = real_split(documents, fraction, seed)
        run.train_ids[:] = [doc.doc_id for doc in train_docs]
        run.dev_ids[:] = [doc.doc_id for doc in dev_docs]
        return train_docs, dev_docs

    def spy_build(coref_doc: Any, document: Document) -> Any:
        entry = real_build(coref_doc, document)
        run.entries[coref_doc.doc_id] = entry
        return entry

    def spy_train(model: Any, examples: Any, *args: Any, **kwargs: Any) -> Any:
        run.train_ranker_calls.append((list(examples), dict(kwargs)))
        return real_train(model, examples, *args, **kwargs)

    def spy_link(model: Any, examples: Any) -> Any:
        run.link_calls.append(list(examples))
        return real_link(model, examples)

    def spy_evaluate(model: Any, examples: Any) -> Any:
        run.evaluate_calls.append(list(examples))
        return real_evaluate(model, examples)

    def spy_count(model: Any, examples: Any) -> Any:
        run.count_masked_calls.append(list(examples))
        return real_count(model, examples)

    for name, spy in (
        ("split_documents", spy_split),
        ("build_document", spy_build),
        ("train_ranker", spy_train),
        ("link_records", spy_link),
        ("evaluate", spy_evaluate),
        ("count_masked", spy_count),
    ):
        monkeypatch.setattr(trainer, name, spy)
    run.output.parent.mkdir(parents=True, exist_ok=True)
    argv = _args(inputs, run.output, "--epochs", "2", "--seed", "7", "--dev-fraction", "0.5", "--no-cache", *extra)
    assert trainer.main(argv, pipeline=pipeline) == 0
    assert set(run.entries) == set(run.train_ids) | set(run.dev_ids)
    return run


def _ids(examples: Iterable[Any]) -> list[int]:
    return sorted(id(example) for example in examples)


def test_main_trains_on_pre_sieve_and_post_sieve_training_examples(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    run = _spied_run(pipeline, inputs, tmp_path, monkeypatch)

    assert len(run.train_ranker_calls) == 1
    examples, _ = run.train_ranker_calls[0]
    pre, post = run.train_examples("pre_sieve_example"), run.train_examples("example")
    assert pre, "the fixture's training documents have pre-sieve anaphors"
    assert _ids(examples) == _ids([*post, *pre])
    assert not set(_ids(examples)) & set(_ids([*run.dev_examples("example"), *run.dev_examples("pre_sieve_example")]))


def test_dev_metrics_and_epoch_selection_ignore_pre_sieve_examples(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """AC2 / AC6: link_records (threshold calibration and best epoch) and evaluate see only post-sieve dev examples."""
    run = _spied_run(pipeline, inputs, tmp_path, monkeypatch)

    dev_post = run.dev_examples("example")
    dev_pre = run.dev_examples("pre_sieve_example")
    assert dev_pre and dev_post, "the fixture's dev documents have both kinds of example"
    assert len(run.link_calls) >= 2
    for examples in run.link_calls:
        assert _ids(examples) == _ids(dev_post)
    assert len(run.evaluate_calls) == 1
    assert _ids(run.evaluate_calls[0]) == _ids(dev_post)
    for examples in run.count_masked_calls:
        assert not set(_ids(examples)) & set(_ids(dev_pre))
    assert _metrics(run.output)["link_metrics"]["anaphors"] == sum(len(ex.targets) for ex in dev_post)


def test_masked_train_mentions_count_both_kinds_of_training_example(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    run = _spied_run(pipeline, inputs, tmp_path, monkeypatch)

    train_all = _ids([*run.train_examples("example"), *run.train_examples("pre_sieve_example")])
    assert any(_ids(examples) == train_all for examples in run.count_masked_calls)
    assert any(_ids(examples) == _ids(run.dev_examples("example")) for examples in run.count_masked_calls)


def test_main_forwards_the_no_antecedent_weight_and_records_it(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    run = _spied_run(pipeline, inputs, tmp_path, monkeypatch, "--no-antecedent-weight", "2.5")

    [(_, kwargs)] = run.train_ranker_calls
    assert kwargs.get("no_antecedent_weight") == pytest.approx(2.5)
    assert _metrics(run.output)["no_antecedent_weight"] == pytest.approx(2.5)


def _anaphor_counts(examples: Sequence[Any]) -> dict[str, int]:
    return {
        "anaphors": sum(len(example.targets) for example in examples),
        "with_gold_antecedent": sum(_with_gold(example) for example in examples),
    }


def test_metrics_json_reports_training_anaphors_for_pre_and_post_sieve_examples(
    pipeline: Any, inputs: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """AC4: counted over the training examples only; a gold antecedent is a gold set other than ``{0}``."""
    run = _spied_run(pipeline, inputs, tmp_path, monkeypatch)

    reported = _metrics(run.output)["training_anaphors"]
    expected = {
        "pre_sieve": _anaphor_counts(run.train_examples("pre_sieve_example")),
        "post_sieve": _anaphor_counts(run.train_examples("example")),
    }
    assert reported == expected
    # The sieves resolve the repeated names, so far more pre-sieve anaphors have a gold antecedent.
    assert reported["pre_sieve"]["with_gold_antecedent"] > reported["post_sieve"]["with_gold_antecedent"]
    assert reported["pre_sieve"]["anaphors"] > reported["post_sieve"]["anaphors"]
