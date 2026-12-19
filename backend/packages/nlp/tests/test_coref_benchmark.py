"""Story 116: multi-genre real-world coreference benchmark and quality gates.

Interface under test (approved design, ``lang3s.nlp.pipeline.coref.eval.benchmark``; the package root re-exports
nothing):

- ``GENRES = ("political_news", "business_ma", "narrative_dialogue", "technical", "precision_trap")`` and
  ``TRAP_KINDS = ("same_surname", "korea", "us_pronoun", "pleonastic_it", "unattributed_quote")``.
- ``PROFILES = {"hobbs": {"hobbs"}, "sieve": {"sieve"}, "sieve+hobbs": {"sieve", "hobbs"},
  "hybrid": {"sieve", "neural", "hobbs"}}`` (frozensets, in that order).
- ``BenchmarkDocument(GoldDocument)`` - frozen; adds ``genre``, ``negative_pairs`` (``(span_a, span_b, kind)`` token
  spans) and ``non_referential`` (``(span, kind)``).
- ``align_char_span(document, start_char, end_char)`` - the token span ``[start, end)`` whose first token starts at
  ``start_char`` and whose last token ends at ``end_char`` (token ``Metadata.START_CHAR``/``END_CHAR``), else ``None``.
- ``load_benchmark(path)`` - validates the JSON fixture, parses every document with ``core_nlp("en", ...)`` and aligns
  every gold, negative-pair and non-referential mention. A mention whose text does not match the text at its offset or
  whose characters do not align to token boundaries raises ``BenchmarkAlignmentError`` (a ``ValueError``) naming the
  document and the mention; a malformed fixture raises ``ValueError`` (pydantic's ``ValidationError`` included).
- ``run_profiles(docs, profiles, *, ranker=None) -> dict[str, ProfileRun]`` - per profile builds
  ``HybridCorefPipeline(ranker=ranker, stages=stages)`` through the module-level name ``_benchmark.HybridCorefPipeline``
  and runs it on ``doc.document.model_copy(deep=True)``; ``ProfileRun(name, documents, evaluation)`` keeps the resolved
  copies in input order and their exact-match ``CorpusEvaluation``. The input documents are never modified.
- ``trap_violations(gold, predicted) -> list[TrapViolation]`` - negative pairs sharing a predicted cluster and
  non-referential spans inside any predicted cluster.

The benchmark is parsed with the installed ``en_core_web_sm`` (no download, no GPU) once per module fixture. The neural
stage is exercised with a deterministic stub ranker (cosine similarity of the mention embeddings) and deterministic
embeddings: the tokens of each gold ``nominal_alias`` cluster's mentions share one vector, every other token gets its
own seeded random vector. No ``coref.pt`` is read.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
import torch

from lang3s.core import config
from lang3s.nlp.pipeline.coref.eval import benchmark as _benchmark
from lang3s.nlp.pipeline.coref.eval.benchmark import (
    GENRES,
    PROFILES,
    TRAP_KINDS,
    BenchmarkAlignmentError,
    BenchmarkDocument,
    ProfileRun,
    align_char_span,
    load_benchmark,
    run_profiles,
    trap_violations,
)
from lang3s.nlp.pipeline.coref.eval.coref_eval import (
    PHENOMENA,
    CorpusEvaluation,
    GoldDocument,
    extract_predicted_clusters,
)
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

FIXTURE = Path(__file__).parent / "fixtures" / "coref_benchmark.json"
DIM = config.semantic_embedding_dimension
DETERMINISTIC_PROFILES = {"hobbs": PROFILES["hobbs"], "sieve+hobbs": PROFILES["sieve+hobbs"]}

Span = tuple[int, int]


# --------------------------------------------------------------------------------------------------------------------
# Helpers and fixtures
# --------------------------------------------------------------------------------------------------------------------


def _parse(text: str, document_id: str = "doc") -> Document:
    doc = Document.create_text_document(
        document_id=document_id,
        document_title=document_id,
        text_content=text,
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
    return doc


def _surface(document: Document, span: Span) -> str:
    tokens = document.text.tokens[span[0] : span[1]]
    return document.text.content[tokens[0].get(Metadata.START_CHAR) : tokens[-1].get(Metadata.END_CHAR)]


def _all_mentions(raw_doc: dict[str, Any]) -> list[dict[str, Any]]:
    mentions = [m for cluster in raw_doc["clusters"] for m in cluster["mentions"]]
    mentions += [p[side] for p in raw_doc["negative_pairs"] for side in ("a", "b")]
    mentions += [n["mention"] for n in raw_doc["non_referential"]]
    return mentions


def _write(tmp_path: Path, data: dict[str, Any]) -> Path:
    path = tmp_path / "benchmark.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# Apple(0) bought(1) a(2) startup(3) .(4) The(5) tech(6) giant(7) paid(8) cash(9) for(10) its(11) engineers(12) .(13)
# It(14) is(15) unclear(16) why(17) .(18)
MINI_TEXT = "Apple bought a startup. The tech giant paid cash for its engineers. It is unclear why."
MINI_ITS_START = MINI_TEXT.index("its")


def _mini_benchmark(**overrides: Any) -> dict[str, Any]:
    """A one-document benchmark: ``Apple`` / ``The tech giant`` / ``its`` and a pleonastic ``It``."""
    text = MINI_TEXT
    document = {
        "name": "mini-01",
        "genre": "business_ma",
        "text": text,
        "clusters": [
            {
                "phenomena": ["nominal_alias", "pronominal"],
                "mentions": [
                    {"text": "Apple", "start": 0},
                    {"text": "The tech giant", "start": text.index("The tech giant")},
                    {"text": "its", "start": text.index("its")},
                ],
            }
        ],
        "negative_pairs": [],
        "non_referential": [{"kind": "pleonastic_it", "mention": {"text": "It", "start": text.index("It is")}}],
    }
    document.update(overrides)
    return {"version": 1, "documents": [document]}


@pytest.fixture(scope="module")
def raw() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def benchmark() -> list[BenchmarkDocument]:
    return load_benchmark(FIXTURE)


@pytest.fixture(scope="module")
def deterministic_runs(benchmark: list[BenchmarkDocument]) -> tuple[dict[str, ProfileRun], list[str]]:
    """``hobbs`` and ``sieve+hobbs`` over the benchmark, plus the documents' JSON dumps from before the run."""
    before = [doc.document.model_dump_json() for doc in benchmark]
    return run_profiles(benchmark, DETERMINISTIC_PROFILES), before


def _violations(gold_docs: Sequence[BenchmarkDocument], run: ProfileRun) -> list[Any]:
    return [
        v for gold, predicted in zip(gold_docs, run.documents, strict=True) for v in trap_violations(gold, predicted)
    ]


# ====================================================================================================================
# AC1: at least 15 realistic multi-sentence, multi-paragraph documents across five genres
# ====================================================================================================================


def test_ac1_genres_and_trap_kinds_constants():
    assert GENRES == ("political_news", "business_ma", "narrative_dialogue", "technical", "precision_trap")
    assert TRAP_KINDS == ("same_surname", "korea", "us_pronoun", "pleonastic_it", "unattributed_quote")


def test_ac1_fixture_has_at_least_15_documents(raw: dict[str, Any], benchmark: list[BenchmarkDocument]):
    assert raw["version"] == 1
    assert len(raw["documents"]) >= 15
    assert len(benchmark) == len(raw["documents"])


def test_ac1_every_genre_has_at_least_three_documents(raw: dict[str, Any]):
    genres = Counter(doc["genre"] for doc in raw["documents"])
    assert set(genres) == set(GENRES)
    assert all(genres[genre] >= 3 for genre in GENRES), genres


def test_ac1_document_names_are_unique(raw: dict[str, Any]):
    names = [doc["name"] for doc in raw["documents"]]
    assert all(names)
    assert len(names) == len(set(names))


def test_ac1_every_document_is_multi_sentence(benchmark: list[BenchmarkDocument]):
    short = [doc.name for doc in benchmark if len(doc.document.text.sentences) < 3]
    assert not short, f"documents with fewer than 3 sentences: {short}"


def test_ac1_several_documents_are_multi_paragraph(raw: dict[str, Any]):
    multi = [doc["name"] for doc in raw["documents"] if "\n\n" in doc["text"].strip()]
    assert len(multi) >= 5, multi


def test_ac1_loaded_documents_keep_name_genre_and_order(raw: dict[str, Any], benchmark: list[BenchmarkDocument]):
    assert [(doc.name, doc.genre) for doc in benchmark] == [(d["name"], d["genre"]) for d in raw["documents"]]
    assert all(isinstance(doc, BenchmarkDocument) and isinstance(doc, GoldDocument) for doc in benchmark)
    assert all(doc.document.text.content == d["text"] for doc, d in zip(benchmark, raw["documents"], strict=True))


# ====================================================================================================================
# AC2: phenomenon tags and explicit negative-pair precision traps
# ====================================================================================================================


def test_ac2_gold_clusters_follow_the_conll_convention(raw: dict[str, Any]):
    singletons = [
        (doc["name"], [m["text"] for m in cluster["mentions"]])
        for doc in raw["documents"]
        for cluster in doc["clusters"]
        if len(cluster["mentions"]) < 2
    ]
    assert not singletons, f"gold clusters with fewer than 2 mentions: {singletons}"


def test_ac2_every_phenomenon_is_tagged_at_least_once(raw: dict[str, Any]):
    tagged = Counter(p for doc in raw["documents"] for cluster in doc["clusters"] for p in cluster["phenomena"])
    assert set(tagged) <= set(PHENOMENA)
    assert set(PHENOMENA) <= set(tagged), f"untagged phenomena: {set(PHENOMENA) - set(tagged)}"


def test_ac2_every_trap_kind_is_present(raw: dict[str, Any]):
    kinds = {p["kind"] for doc in raw["documents"] for p in doc["negative_pairs"]}
    kinds |= {n["kind"] for doc in raw["documents"] for n in doc["non_referential"]}
    assert kinds <= set(TRAP_KINDS)
    assert set(TRAP_KINDS) <= kinds, f"missing trap kinds: {set(TRAP_KINDS) - kinds}"


@pytest.mark.parametrize(
    ("kind", "a", "b"),
    [
        ("same_surname", "John Smith", "Mary Smith"),
        ("korea", "North Korea", "South Korea"),
        ("us_pronoun", "US", "us"),
    ],
)
def test_ac2_named_negative_pairs_are_annotated(raw: dict[str, Any], kind: str, a: str, b: str):
    pairs = [
        (p["a"]["text"], p["b"]["text"]) for doc in raw["documents"] for p in doc["negative_pairs"] if p["kind"] == kind
    ]

    def names(side: str, expected: str) -> bool:
        return side == expected or side.endswith(" " + expected)

    assert any(names(x, a) and names(y, b) or names(x, b) and names(y, a) for x, y in pairs), pairs


def test_ac2_pleonastic_it_is_annotated_as_non_referential(raw: dict[str, Any]):
    mentions = [n["mention"]["text"] for doc in raw["documents"] for n in doc["non_referential"]]
    kinds = [n["kind"] for doc in raw["documents"] for n in doc["non_referential"]]
    assert "pleonastic_it" in kinds
    assert all(text.lower() == "it" for text, kind in zip(mentions, kinds, strict=True) if kind == "pleonastic_it")


def test_ac2_unattributed_quote_pairs_a_quoted_first_person_pronoun(raw: dict[str, Any]):
    pairs = [
        (doc["text"], p) for doc in raw["documents"] for p in doc["negative_pairs"] if p["kind"] == "unattributed_quote"
    ]
    assert pairs
    for text, pair in pairs:
        quoted = [side for side in (pair["a"], pair["b"]) if side["text"].lower() in ("i", "me", "my")]
        assert quoted, pair
        assert text[: quoted[0]["start"]].count('"') % 2 == 1, "the first-person pronoun must sit inside a quote"


def test_ac2_negative_pairs_never_join_one_gold_cluster(benchmark: list[BenchmarkDocument]):
    for doc in benchmark:
        for a, b, kind in doc.negative_pairs:
            assert kind in TRAP_KINDS
            assert not any(a in c.spans and b in c.spans for c in doc.clusters), (doc.name, kind)
        for span, kind in doc.non_referential:
            assert kind in TRAP_KINDS
            assert not any(span in c.spans for c in doc.clusters), (doc.name, kind)


def test_ac2_loaded_traps_keep_their_kinds_and_spans(raw: dict[str, Any], benchmark: list[BenchmarkDocument]):
    for doc, raw_doc in zip(benchmark, raw["documents"], strict=True):
        assert [kind for _, _, kind in doc.negative_pairs] == [p["kind"] for p in raw_doc["negative_pairs"]]
        assert [(_surface(doc.document, a), _surface(doc.document, b)) for a, b, _ in doc.negative_pairs] == [
            (p["a"]["text"], p["b"]["text"]) for p in raw_doc["negative_pairs"]
        ]
        assert [(_surface(doc.document, s), kind) for s, kind in doc.non_referential] == [
            (n["mention"]["text"], n["kind"]) for n in raw_doc["non_referential"]
        ]


# ====================================================================================================================
# AC4: gold token-span alignment against spaCy parses
# ====================================================================================================================


def test_ac4_every_gold_mention_matches_the_text_at_its_offset(raw: dict[str, Any]):
    mismatched = [
        (doc["name"], m)
        for doc in raw["documents"]
        for m in _all_mentions(doc)
        if doc["text"][m["start"] : m["start"] + len(m["text"])] != m["text"]
    ]
    assert not mismatched, mismatched


def test_ac4_every_gold_mention_aligns_to_spacy_token_boundaries(
    raw: dict[str, Any], benchmark: list[BenchmarkDocument]
):
    misaligned = []
    for doc, raw_doc in zip(benchmark, raw["documents"], strict=True):
        for m in _all_mentions(raw_doc):
            span = align_char_span(doc.document, m["start"], m["start"] + len(m["text"]))
            if span is None or _surface(doc.document, span) != m["text"]:
                misaligned.append((doc.name, m["text"], m["start"]))
    assert not misaligned, misaligned


def test_ac4_loaded_gold_clusters_are_the_aligned_token_spans(raw: dict[str, Any], benchmark: list[BenchmarkDocument]):
    for doc, raw_doc in zip(benchmark, raw["documents"], strict=True):
        assert len(doc.clusters) == len(raw_doc["clusters"])
        for cluster, raw_cluster in zip(doc.clusters, raw_doc["clusters"], strict=True):
            expected = tuple(
                align_char_span(doc.document, m["start"], m["start"] + len(m["text"])) for m in raw_cluster["mentions"]
            )
            assert tuple(cluster.spans) == expected
            assert cluster.phenomena == frozenset(raw_cluster["phenomena"])
            assert [_surface(doc.document, span) for span in cluster.spans] == [
                m["text"] for m in raw_cluster["mentions"]
            ]


@pytest.fixture(scope="module")
def apple_doc() -> Document:
    # Apple(0:0-5) 's(1:5-7) tech(2:8-12) giant(3:13-18) bought(4:19-25) Lumen(5:26-31) Audio(6:32-37) .(7:37-38)
    return _parse("Apple's tech giant bought Lumen Audio.")


@pytest.mark.parametrize(
    ("start_char", "end_char", "expected"),
    [
        (0, 5, (0, 1)),
        (0, 7, (0, 2)),
        (8, 18, (2, 4)),
        (26, 37, (5, 7)),
        (0, 38, (0, 8)),
        (1, 5, None),
        (0, 4, None),
        (8, 15, None),
        (9, 18, None),
        (7, 12, None),
    ],
    ids=[
        "single-token",
        "with-possessive",
        "multi-token",
        "proper-name",
        "whole-document",
        "mid-token-start",
        "mid-token-end",
        "end-inside-last-token",
        "start-inside-first-token",
        "start-on-whitespace",
    ],
)
def test_ac4_align_char_span(apple_doc: Document, start_char: int, end_char: int, expected: Span | None):
    assert align_char_span(apple_doc, start_char, end_char) == expected


def test_ac4_load_benchmark_accepts_a_valid_fixture(tmp_path: Path):
    docs = load_benchmark(_write(tmp_path, _mini_benchmark()))

    assert len(docs) == 1
    doc = docs[0]
    assert (doc.name, doc.genre) == ("mini-01", "business_ma")
    assert [tuple(c.spans) for c in doc.clusters] == [((0, 1), (5, 8), (11, 12))]
    assert doc.clusters[0].phenomena == frozenset({"nominal_alias", "pronominal"})
    assert doc.non_referential == (((14, 15), "pleonastic_it"),)
    assert doc.negative_pairs == ()


def test_ac4_mention_text_not_at_its_offset_raises_alignment_error(tmp_path: Path):
    data = _mini_benchmark()
    data["documents"][0]["clusters"][0]["mentions"][1] = {"text": "The tech titan", "start": 24}

    with pytest.raises(BenchmarkAlignmentError) as excinfo:
        load_benchmark(_write(tmp_path, data))

    assert "mini-01" in str(excinfo.value)
    assert "The tech titan" in str(excinfo.value)


def test_ac4_shifted_offset_raises_alignment_error(tmp_path: Path):
    data = _mini_benchmark()
    data["documents"][0]["clusters"][0]["mentions"][1]["start"] += 1

    with pytest.raises(BenchmarkAlignmentError, match="mini-01"):
        load_benchmark(_write(tmp_path, data))


def test_ac4_mention_inside_a_token_raises_alignment_error(tmp_path: Path):
    text = "Applesauce is sweet. It is sticky, and the sauce sells well."
    data = _mini_benchmark(
        text=text,
        clusters=[
            {
                "phenomena": [],
                "mentions": [{"text": "Apple", "start": 0}, {"text": "the sauce", "start": text.index("the sauce")}],
            }
        ],
        non_referential=[],
    )

    with pytest.raises(BenchmarkAlignmentError) as excinfo:
        load_benchmark(_write(tmp_path, data))

    assert "mini-01" in str(excinfo.value)
    assert "Apple" in str(excinfo.value)


def test_ac4_misaligned_negative_pair_raises_alignment_error(tmp_path: Path):
    data = _mini_benchmark(
        negative_pairs=[
            {"kind": "same_surname", "a": {"text": "Appl", "start": 0}, "b": {"text": "its", "start": MINI_ITS_START}}
        ]
    )

    with pytest.raises(BenchmarkAlignmentError, match="Appl"):
        load_benchmark(_write(tmp_path, data))


def test_ac4_alignment_error_is_a_value_error():
    assert issubclass(BenchmarkAlignmentError, ValueError)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["documents"][0].pop("text"),
        lambda d: d["documents"][0]["clusters"][0]["mentions"][0].pop("start"),
        lambda d: d["documents"][0]["clusters"][0]["mentions"][0].update(start="zero"),
        lambda d: d["documents"][0]["clusters"][0].update(phenomena=["telepathy"]),
        lambda d: d.pop("documents"),
    ],
    ids=["missing-text", "missing-start", "non-integer-start", "unknown-phenomenon", "missing-documents"],
)
def test_ac4_malformed_fixture_raises_value_error(tmp_path: Path, mutate: Any):
    data = _mini_benchmark()
    mutate(data)

    with pytest.raises(ValueError):
        load_benchmark(_write(tmp_path, data))


@pytest.mark.parametrize(
    "content",
    ['{"version": 1, "documents": [', "{'version': 1}", '{"version": 1,}', "", "not json at all"],
    ids=["truncated", "single-quotes", "trailing-comma", "empty", "plain-text"],
)
def test_ac4_invalid_json_syntax_raises_value_error(tmp_path: Path, content: str):
    path = tmp_path / "broken.json"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(ValueError):
        load_benchmark(path)


# ====================================================================================================================
# run_profiles and PROFILES
# ====================================================================================================================


def test_profiles_are_the_four_stage_profiles_in_order():
    assert list(PROFILES) == ["hobbs", "sieve", "sieve+hobbs", "hybrid"]
    assert PROFILES == {
        "hobbs": frozenset({"hobbs"}),
        "sieve": frozenset({"sieve"}),
        "sieve+hobbs": frozenset({"sieve", "hobbs"}),
        "hybrid": frozenset({"sieve", "neural", "hobbs"}),
    }


def test_run_profiles_returns_one_run_per_profile_in_order(
    benchmark: list[BenchmarkDocument], deterministic_runs: tuple[dict[str, ProfileRun], list[str]]
):
    runs, _ = deterministic_runs

    assert list(runs) == ["hobbs", "sieve+hobbs"]
    for name, run in runs.items():
        assert run.name == name
        assert isinstance(run.evaluation, CorpusEvaluation)
        assert [e.name for e in run.evaluation.documents] == [doc.name for doc in benchmark]
        assert len(run.documents) == len(benchmark)
        assert all(copy is not doc.document for copy, doc in zip(run.documents, benchmark, strict=True))
        assert [copy.text.content for copy in run.documents] == [doc.document.text.content for doc in benchmark]


def test_run_profiles_leaves_the_input_documents_unmodified(
    benchmark: list[BenchmarkDocument], deterministic_runs: tuple[dict[str, ProfileRun], list[str]]
):
    _, before = deterministic_runs

    assert [doc.document.model_dump_json() for doc in benchmark] == before
    assert all(e.get(Metadata.COREF) is None for doc in benchmark for e in doc.document.text.entities)


def test_run_profiles_builds_each_pipeline_with_its_stages_and_the_ranker(
    monkeypatch: pytest.MonkeyPatch, benchmark: list[BenchmarkDocument]
):
    built: list[tuple[Any, frozenset[str]]] = []
    ran: list[Document] = []

    class FakePipeline:
        def __init__(self, ranker: Any = None, stages: Collection[str] = ()) -> None:
            built.append((ranker, frozenset(stages)))

        def run(self, document: Document) -> None:
            ran.append(document)

    monkeypatch.setattr(_benchmark, "HybridCorefPipeline", FakePipeline)
    ranker = object()
    docs = benchmark[:2]

    runs = run_profiles(docs, {"a": {"hobbs"}, "b": {"sieve", "neural", "hobbs"}}, ranker=ranker)

    assert list(runs) == ["a", "b"]
    assert built == [(ranker, frozenset({"hobbs"})), (ranker, frozenset({"sieve", "neural", "hobbs"}))]
    assert len(ran) == 4
    assert all(d is not doc.document for d in ran for doc in docs)
    assert all(x is y for x, y in zip(runs["a"].documents, ran[:2], strict=True))
    assert all(x is y for x, y in zip(runs["b"].documents, ran[2:], strict=True))


# ====================================================================================================================
# AC5: sieve+hobbs beats hobbs, reaches CoNLL F1 >= 0.70 and makes no precision-trap merges
# ====================================================================================================================


def test_ac5_sieve_hobbs_beats_hobbs_alone_on_conll_f1(deterministic_runs: tuple[dict[str, ProfileRun], list[str]]):
    runs, _ = deterministic_runs
    hobbs = runs["hobbs"].evaluation.metrics.conll_f1
    sieve_hobbs = runs["sieve+hobbs"].evaluation.metrics.conll_f1

    assert sieve_hobbs > hobbs, f"sieve+hobbs {sieve_hobbs:.4f} <= hobbs {hobbs:.4f}"


def test_ac5_sieve_hobbs_reaches_conll_f1_of_at_least_0_70(
    deterministic_runs: tuple[dict[str, ProfileRun], list[str]],
):
    runs, _ = deterministic_runs
    evaluation = runs["sieve+hobbs"].evaluation
    per_document = {d.name: round(d.metrics.conll_f1, 4) for d in evaluation.documents}

    assert evaluation.metrics.conll_f1 >= 0.70, (
        f"sieve+hobbs CoNLL F1 {evaluation.metrics.conll_f1:.4f} < 0.70; per document: {per_document}"
    )


def test_ac5_sieve_hobbs_merges_no_precision_trap(
    benchmark: list[BenchmarkDocument], deterministic_runs: tuple[dict[str, ProfileRun], list[str]]
):
    runs, _ = deterministic_runs

    violations = _violations(benchmark, runs["sieve+hobbs"])

    assert violations == [], "precision-trap violations: " + "; ".join(
        f"{v.document} {v.kind} {list(v.mentions)}" for v in violations
    )


# ====================================================================================================================
# AC6: the neural stage links lexically dissimilar aliases and improves recall without trap regressions
# ====================================================================================================================

LINK_SCORE = 5.0
NO_LINK_SCORE = -5.0
COSINE_THRESHOLD = 0.9


class StubRanker:
    """Deterministic ``FastCorefRanker`` stand-in: a high score when the embeddings' cosine exceeds the threshold."""

    def __init__(self) -> None:
        self.dummy_score = torch.tensor([0.0])
        self.max_distance_bins = 10
        self.device = "cpu"
        self.calls = 0

    def eval(self) -> StubRanker:
        return self

    def batch_predict(
        self, m_dict: dict[str, torch.Tensor], c_dict: dict[str, torch.Tensor], distances: torch.Tensor
    ) -> torch.Tensor:
        self.calls += 1
        cosine = torch.nn.functional.cosine_similarity(m_dict["emb"], c_dict["emb"], dim=1)
        return torch.where(cosine > COSINE_THRESHOLD, torch.tensor(LINK_SCORE), torch.tensor(NO_LINK_SCORE))

    def no_antecedent_scores(self, m_dict: dict[str, torch.Tensor]) -> torch.Tensor:
        """Story 130: the pass compares against each anaphor's own no-antecedent score (here the dummy score)."""
        return self.dummy_score.expand(m_dict["emb"].shape[0])


def _assign_alias_embeddings(doc: BenchmarkDocument, seed: int) -> None:
    """Tokens of each gold ``nominal_alias`` cluster's mentions share one vector; every other token gets its own.

    Span annotations (noun chunks, entities) get the mean of their tokens' vectors, as the production embedding
    back-fill does.
    """
    rng = np.random.default_rng(seed)
    tokens = doc.document.text.tokens
    shared: dict[int, np.ndarray] = {}
    for cluster in doc.clusters:
        if "nominal_alias" not in cluster.phenomena:
            continue
        vector = rng.standard_normal(DIM).astype(np.float32)
        for start, end in cluster.spans:
            for index in range(start, end):
                shared.setdefault(index, vector)
    for token in tokens:
        token.embedding = shared.get(token.start, rng.standard_normal(DIM).astype(np.float32))
    for annotation in doc.document.text.annotations:
        if annotation.type_ in (AnnotationTypes.TOKEN, AnnotationTypes.SENTENCE):
            continue
        annotation.embedding = np.mean([t.embedding for t in tokens[annotation.start : annotation.end]], axis=0)


@pytest.fixture(scope="module")
def neural_runs() -> tuple[list[BenchmarkDocument], dict[str, ProfileRun], StubRanker]:
    """A freshly loaded benchmark with alias embeddings, run with ``sieve+hobbs`` and ``hybrid`` (stub ranker)."""
    docs = load_benchmark(FIXTURE)
    for seed, doc in enumerate(docs):
        _assign_alias_embeddings(doc, seed)
    ranker = StubRanker()
    profiles = {"sieve+hobbs": PROFILES["sieve+hobbs"], "hybrid": PROFILES["hybrid"]}
    return docs, run_profiles(docs, profiles, ranker=cast(Any, ranker)), ranker


def _apple_alias(docs: Sequence[BenchmarkDocument]) -> tuple[int, Span, Span]:
    """The document index and spans of the gold ``nominal_alias`` pair ``Apple`` / ``the tech giant``."""
    for index, doc in enumerate(docs):
        for cluster in doc.clusters:
            if "nominal_alias" not in cluster.phenomena:
                continue
            by_text = {_surface(doc.document, span).lower(): span for span in cluster.spans}
            if "apple" in by_text and "the tech giant" in by_text:
                return index, by_text["apple"], by_text["the tech giant"]
    raise AssertionError("no gold nominal_alias cluster links 'Apple' with 'the tech giant'")


def test_ac6_benchmark_has_the_apple_tech_giant_alias(benchmark: list[BenchmarkDocument]):
    index, apple, giant = _apple_alias(benchmark)

    assert benchmark[index].genre == "business_ma"
    assert apple != giant


def test_ac6_sieve_hobbs_alone_does_not_link_the_tech_giant_to_apple(
    neural_runs: tuple[list[BenchmarkDocument], dict[str, ProfileRun], StubRanker],
):
    docs, runs, _ = neural_runs
    index, apple, giant = _apple_alias(docs)

    predicted = extract_predicted_clusters(runs["sieve+hobbs"].documents[index])

    assert not any(apple in cluster and giant in cluster for cluster in predicted)


def test_ac6_hybrid_links_apple_with_the_tech_giant(
    neural_runs: tuple[list[BenchmarkDocument], dict[str, ProfileRun], StubRanker],
):
    docs, runs, ranker = neural_runs
    index, apple, giant = _apple_alias(docs)

    predicted = extract_predicted_clusters(runs["hybrid"].documents[index])

    assert ranker.calls > 0
    assert any(apple in cluster and giant in cluster for cluster in predicted), [sorted(c) for c in predicted]


def test_ac6_hybrid_improves_recall_over_sieve_hobbs(
    neural_runs: tuple[list[BenchmarkDocument], dict[str, ProfileRun], StubRanker],
):
    _, runs, _ = neural_runs
    hybrid = runs["hybrid"].evaluation.metrics
    baseline = runs["sieve+hobbs"].evaluation.metrics

    assert hybrid.muc.recall > baseline.muc.recall
    assert hybrid.b_cubed.recall > baseline.b_cubed.recall
    assert hybrid.conll_f1 >= baseline.conll_f1


def test_ac6_hybrid_adds_no_precision_trap_violation(
    neural_runs: tuple[list[BenchmarkDocument], dict[str, ProfileRun], StubRanker],
):
    docs, runs, _ = neural_runs

    baseline = set(_violations(docs, runs["sieve+hobbs"]))
    regressions = [v for v in _violations(docs, runs["hybrid"]) if v not in baseline]

    assert regressions == [], "precision-trap regressions: " + "; ".join(
        f"{v.document} {v.kind} {list(v.mentions)}" for v in regressions
    )
