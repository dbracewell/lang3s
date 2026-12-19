"""Story 116: CoNLL-2012 loading, error-cluster helpers and the ``coref-eval`` CLI.

Interface under test (approved design):

- ``load_conll(path) -> list[BenchmarkDocument]`` (``lang3s.nlp.pipeline.coref``) reads ``.v4_gold_conll`` files:
  ``#begin document (<name>); part <NNN>`` / ``#end document`` blocks of whitespace-separated columns, the word in
  column 3 and the coreference in the last column (``-``, ``(3``, ``3)``, ``(3)``, ``(1|(2)``), blank lines between
  sentences. The text is the words joined by single spaces (sentences joined by a space too), the gold clusters are the
  coreference chains with at least two mentions, the name is ``"<name>_<part>"`` and the genre ``"conll"``. Documents
  are parsed with ``core_nlp`` and aligned like the JSON benchmark.
- ``load_dataset(path)`` dispatches ``.json`` to ``load_benchmark`` and ``*_conll`` / ``*.conll`` to ``load_conll``;
  any other suffix raises ``ValueError``.
- ``false_merges(gold, predicted)`` / ``false_splits(gold, predicted) -> list[ErrorCluster]`` and
  ``trap_violations(gold, predicted) -> list[TrapViolation]``. ``ErrorCluster(document, mentions, entities)`` lists the
  mentions' surface texts in document order; ``entities`` is the number of gold entities a predicted cluster mixes
  (a predicted mention outside every gold cluster counts as its own entity) or the number of predicted pieces a gold
  cluster is split into (a gold mention in no predicted cluster is its own piece). Both lists are sorted by
  ``entities`` descending, then mention count descending.
- ``lang3s.nlp.coref_benchmark.coref_eval_cli`` (registered on the ``lang3s.nlp.__main__`` ``cli`` group as
  ``coref-eval``) with ``--dataset PATH`` (required, must exist), ``--profile`` (repeatable choice of ``PROFILES``,
  default all four) and ``--top N`` (default 5). It skips ``hybrid`` with a ``Skipping profile 'hybrid'`` line naming
  ``coref.pt`` when ``config.models_dir / "coref.pt"`` is missing, otherwise passes
  ``HybridCorefPipeline.load().ranker`` to ``run_profiles``. It prints ``ComparisonReport.format_table()``,
  ``format_phenomenon_table()``, and per profile a ``False merges`` and a ``False splits`` section with up to
  ``--top`` error clusters and a ``trap violations`` count.
  **The ``--top`` test assumes the CLI calls ``false_merges``/``false_splits`` through its module-level names**
  (``monkeypatch.setattr(coref_benchmark, "false_merges", ...)`` must intercept the call), and the hybrid test assumes
  it looks ``HybridCorefPipeline`` up through its module-level name.

Documents are parsed with the installed ``en_core_web_sm``; predicted clusters are stamped by hand as ``ENTITY``
annotations with ``Metadata.COREF`` ids. No model download, no GPU, no real ``coref.pt``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

import pytest
import torch
from click.testing import CliRunner

from lang3s.core import config
from lang3s.nlp import coref_benchmark
from lang3s.nlp.__main__ import cli
from lang3s.nlp.pipeline.coref.eval.benchmark import (
    BenchmarkDocument,
    ErrorCluster,
    TrapViolation,
    false_merges,
    false_splits,
    load_conll,
    load_dataset,
    trap_violations,
)
from lang3s.nlp.pipeline.coref.eval.coref_eval import GoldCluster
from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

Span = tuple[int, int]

# --------------------------------------------------------------------------------------------------------------------
# A small CoNLL-2012 file
# --------------------------------------------------------------------------------------------------------------------

# Part 000, tokens (spaCy splits exactly at the spaces):
# John(0) Smith(1) met(2) Mary(3) Smith(4) in(5) Paris(6) .(7) | He(8) told(9) her(10) sister(11) that(12) the(13)
# city(14) was(15) lovely(16) .(17) | She(18) agreed(19) with(20) the(21) plan(22) .(23)
# Chains: 0 = John Smith, He; 1 = Mary Smith, her; 2 = Paris, the city; 4 = her sister, She; 9 = the plan (singleton).
PART_000 = [
    [
        ("John", "(0"),
        ("Smith", "0)"),
        ("met", "-"),
        ("Mary", "(1"),
        ("Smith", "1)"),
        ("in", "-"),
        ("Paris", "(2)"),
        (".", "-"),
    ],
    [
        ("He", "(0)"),
        ("told", "-"),
        ("her", "(4|(1)"),
        ("sister", "4)"),
        ("that", "-"),
        ("the", "(2"),
        ("city", "2)"),
        ("was", "-"),
        ("lovely", "-"),
        (".", "-"),
    ],
    [
        ("She", "(4)"),
        ("agreed", "-"),
        ("with", "-"),
        ("the", "(9"),
        ("plan", "9)"),
        (".", "-"),
    ],
]
PART_000_TEXT = (
    "John Smith met Mary Smith in Paris . He told her sister that the city was lovely . She agreed with the plan ."
)
PART_000_CLUSTERS = {
    frozenset({(0, 2), (8, 9)}),
    frozenset({(3, 5), (10, 11)}),
    frozenset({(6, 7), (13, 15)}),
    frozenset({(10, 12), (18, 19)}),
}

# Part 001: Ann(0) smiled(1) .(2) | She(3) waved(4) .(5)
PART_001 = [[("Ann", "(0)"), ("smiled", "-"), (".", "-")], [("She", "(0)"), ("waved", "-"), (".", "-")]]
DOC_NAME = "bc/test/00/test_00"


def _conll_block(part: str, sentences: Sequence[Sequence[tuple[str, str]]]) -> str:
    lines = [f"#begin document ({DOC_NAME}); part {part}"]
    for sentence in sentences:
        for index, (word, coref) in enumerate(sentence):
            columns = [DOC_NAME, str(int(part)), str(index), word, "NN", "*", "-", "-", "-", "Speaker#1", "*", coref]
            lines.append("   ".join(columns))
        lines.append("")
    lines.append("#end document")
    return "\n".join(lines) + "\n"


@pytest.fixture
def conll_file(tmp_path: Path) -> Path:
    path = tmp_path / "test_00.v4_gold_conll"
    path.write_text(_conll_block("000", PART_000) + _conll_block("001", PART_001), encoding="utf-8")
    return path


# ====================================================================================================================
# load_conll and load_dataset
# ====================================================================================================================


def test_load_conll_reads_every_part_as_a_document(conll_file: Path):
    docs = load_conll(conll_file)

    assert [doc.name for doc in docs] == [f"{DOC_NAME}_000", f"{DOC_NAME}_001"]
    assert all(isinstance(doc, BenchmarkDocument) for doc in docs)
    assert all(doc.genre == "conll" for doc in docs)


def test_load_conll_joins_the_words_with_single_spaces(conll_file: Path):
    docs = load_conll(conll_file)

    assert docs[0].document.text.content == PART_000_TEXT
    assert docs[1].document.text.content == "Ann smiled . She waved ."


def test_load_conll_builds_multi_token_nested_and_single_token_chains_and_drops_singletons(conll_file: Path):
    docs = load_conll(conll_file)

    clusters = {frozenset(cluster.spans) for cluster in docs[0].clusters}
    assert clusters == PART_000_CLUSTERS
    assert len(docs[0].clusters) == 4
    assert all(cluster.phenomena == frozenset() for cluster in docs[0].clusters)
    assert {frozenset(cluster.spans) for cluster in docs[1].clusters} == {frozenset({(0, 1), (3, 4)})}


def test_load_conll_documents_are_parsed(conll_file: Path):
    docs = load_conll(conll_file)

    assert [t.content for t in docs[0].document.text.tokens][:4] == ["John", "Smith", "met", "Mary"]
    assert len(docs[0].document.text.sentences) >= 2
    assert docs[0].negative_pairs == ()
    assert docs[0].non_referential == ()


def test_load_conll_with_an_unclosed_mention_raises_value_error(tmp_path: Path):
    path = tmp_path / "broken.v4_gold_conll"
    path.write_text(_conll_block("000", [[("John", "(0"), ("left", "-"), (".", "-")]]), encoding="utf-8")

    with pytest.raises(ValueError):
        load_conll(path)


def test_load_dataset_dispatches_conll_files(conll_file: Path, tmp_path: Path):
    assert [doc.name for doc in load_dataset(conll_file)] == [f"{DOC_NAME}_000", f"{DOC_NAME}_001"]
    plain = tmp_path / "test_00.conll"
    plain.write_text(conll_file.read_text(encoding="utf-8"), encoding="utf-8")
    assert len(load_dataset(plain)) == 2


def test_load_dataset_dispatches_benchmark_json(tmp_path: Path):
    text = "Ann smiled. She waved."
    path = tmp_path / "mini.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "documents": [
                    {
                        "name": "mini",
                        "genre": "narrative_dialogue",
                        "text": text,
                        "clusters": [
                            {
                                "phenomena": ["pronominal"],
                                "mentions": [{"text": "Ann", "start": 0}, {"text": "She", "start": 12}],
                            }
                        ],
                        "negative_pairs": [],
                        "non_referential": [],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    docs = load_dataset(path)

    assert [(doc.name, doc.genre) for doc in docs] == [("mini", "narrative_dialogue")]
    assert [tuple(c.spans) for c in docs[0].clusters] == [((0, 1), (3, 4))]


@pytest.mark.parametrize("name", ["data.txt", "data.jsonl", "data.csv", "conll"])
def test_load_dataset_rejects_an_unknown_suffix(tmp_path: Path, name: str):
    path = tmp_path / name
    path.write_text("whatever", encoding="utf-8")

    with pytest.raises(ValueError):
        load_dataset(path)


# ====================================================================================================================
# false_merges, false_splits and trap_violations
# ====================================================================================================================

# John(0) Smith(1) met(2) Mary(3) Smith(4) in(5) Paris(6) .(7) He(8) told(9) her(10) that(11) the(12) city(13) was(14)
# lovely(15) .(16) It(17) is(18) clear(19) that(20) Smith(21) liked(22) it(23) .(24)
TRAP_TEXT = "John Smith met Mary Smith in Paris. He told her that the city was lovely. It is clear that Smith liked it."
JOHN, MARY, PARIS, HE, HER, CITY, IT_PLEONASTIC, SMITH, IT = (
    (0, 2),
    (3, 5),
    (6, 7),
    (8, 9),
    (10, 11),
    (12, 14),
    (17, 18),
    (21, 22),
    (23, 24),
)
GOLD_JOHN = (JOHN, HE, SMITH)
GOLD_MARY = (MARY, HER)
GOLD_PARIS = (PARIS, CITY, IT)


def _parse(text: str, document_id: str) -> Document:
    doc = Document.create_text_document(
        document_id=document_id,
        document_title=document_id,
        text_content=text,
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
    return doc


def _gold() -> BenchmarkDocument:
    return BenchmarkDocument(
        document=_parse(TRAP_TEXT, "gold"),
        clusters=[GoldCluster(GOLD_JOHN), GoldCluster(GOLD_MARY), GoldCluster(GOLD_PARIS)],
        name="trap-doc",
        genre="precision_trap",
        negative_pairs=((JOHN, MARY, "same_surname"),),
        non_referential=((IT_PLEONASTIC, "pleonastic_it"),),
    )


def _predicted(clusters: Sequence[Sequence[Span]]) -> Document:
    """The trap text with each cluster stamped: its first span is the canonical entity, the rest carry its id."""
    doc = _parse(TRAP_TEXT, "predicted")
    tokens = doc.text.tokens
    for k, spans in enumerate(clusters):
        canonical = f"pred-{k}"
        for i, (start, end) in enumerate(spans):
            metadata: dict[str, Any] = {}
            if i > 0:
                metadata = {Metadata.COREF: canonical, Metadata.COREF_TEXT: canonical}
            doc.text.add_annotation(
                id=canonical if i == 0 else f"{canonical}-{i}",
                start=start,
                end=end,
                type_=AnnotationTypes.ENTITY,
                value="MISC",
                content=" ".join(t.content for t in tokens[start:end]),
                source="test",
                sentence_index=tokens[start].sentence_index,
                metadata_json=metadata,
            )
    return doc


def test_tokens_of_the_trap_text_are_where_the_spans_expect():
    doc = _parse(TRAP_TEXT, "check")
    tokens = [t.content for t in doc.text.tokens]

    assert tokens[JOHN[0] : JOHN[1]] == ["John", "Smith"]
    assert tokens[CITY[0] : CITY[1]] == ["the", "city"]
    assert tokens[IT_PLEONASTIC[0]] == "It"
    assert tokens[SMITH[0]] == "Smith"
    assert tokens[IT[0]] == "it"


# Predicted clusters:
#   P_MIXED  = John Smith, Mary Smith, her, the city -> 3 gold entities (John, Mary, Paris), 4 mentions
#   P_PRON   = He, Smith, it                         -> 2 gold entities (John, Paris), 3 mentions
#   P_TRAP   = Paris, It (pleonastic, not gold)      -> 2 entities (Paris + It on its own), 2 mentions
P_TRAP = (PARIS, IT_PLEONASTIC)
P_MIXED = (JOHN, MARY, HER, CITY)
P_PRON = (HE, SMITH, IT)


@pytest.fixture(scope="module")
def mixed() -> tuple[BenchmarkDocument, Document]:
    return _gold(), _predicted([P_TRAP, P_MIXED, P_PRON])


def test_false_merges_lists_predicted_clusters_mixing_gold_entities(mixed: tuple[BenchmarkDocument, Document]):
    gold, predicted = mixed

    assert false_merges(gold, predicted) == [
        ErrorCluster(document="trap-doc", mentions=("John Smith", "Mary Smith", "her", "the city"), entities=3),
        ErrorCluster(document="trap-doc", mentions=("He", "Smith", "it"), entities=2),
        ErrorCluster(document="trap-doc", mentions=("Paris", "It"), entities=2),
    ]


def test_false_splits_lists_gold_clusters_spread_over_predicted_clusters(mixed: tuple[BenchmarkDocument, Document]):
    gold, predicted = mixed

    # John: John Smith (P_MIXED), He + Smith (P_PRON) -> 2 pieces; Mary: Mary Smith + her (P_MIXED) -> whole;
    # Paris: Paris (P_TRAP), the city (P_MIXED), it (P_PRON) -> 3 pieces.
    assert false_splits(gold, predicted) == [
        ErrorCluster(document="trap-doc", mentions=("Paris", "the city", "it"), entities=3),
        ErrorCluster(document="trap-doc", mentions=("John Smith", "He", "Smith"), entities=2),
    ]


def test_false_splits_counts_unclustered_gold_mentions_as_their_own_pieces():
    gold = _gold()
    predicted = _predicted([(JOHN, MARY, HER)])

    # John: John Smith (P0), He, Smith unclustered -> 3 pieces; Paris: three unclustered mentions -> 3 pieces;
    # Mary is whole. Ties on pieces and mention count keep a stable order, so compare as a set.
    splits = false_splits(gold, predicted)

    assert len(splits) == 2
    assert set(splits) == {
        ErrorCluster(document="trap-doc", mentions=("John Smith", "He", "Smith"), entities=3),
        ErrorCluster(document="trap-doc", mentions=("Paris", "the city", "it"), entities=3),
    }


def test_false_merges_sort_by_mention_count_when_entity_counts_tie():
    gold = _gold()
    predicted = _predicted([(PARIS, HE), (MARY, CITY, IT)])

    assert false_merges(gold, predicted) == [
        ErrorCluster(document="trap-doc", mentions=("Mary Smith", "the city", "it"), entities=2),
        ErrorCluster(document="trap-doc", mentions=("Paris", "He"), entities=2),
    ]


def test_trap_violations_report_merged_negative_pairs_and_clustered_non_referential_spans(
    mixed: tuple[BenchmarkDocument, Document],
):
    gold, predicted = mixed

    assert sorted(trap_violations(gold, predicted), key=lambda v: v.kind) == [
        TrapViolation(document="trap-doc", kind="pleonastic_it", mentions=("It",)),
        TrapViolation(document="trap-doc", kind="same_surname", mentions=("John Smith", "Mary Smith")),
    ]


def test_perfect_prediction_has_no_errors_and_no_trap_violations():
    gold = _gold()
    predicted = _predicted([GOLD_JOHN, GOLD_MARY, GOLD_PARIS])

    assert false_merges(gold, predicted) == []
    assert false_splits(gold, predicted) == []
    assert trap_violations(gold, predicted) == []


def test_negative_pair_in_different_predicted_clusters_is_no_violation():
    gold = _gold()
    predicted = _predicted([(JOHN, HE), (MARY, HER)])

    assert trap_violations(gold, predicted) == []


# ====================================================================================================================
# AC3: the coref-eval CLI
# ====================================================================================================================


@pytest.fixture
def empty_models_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point ``config.root_dir`` at an empty directory so ``config.models_dir / "coref.pt"`` is missing."""
    monkeypatch.setattr(config, "root_dir", tmp_path / "root")
    assert not (config.models_dir / "coref.pt").exists()
    return config.models_dir


def _invoke(*args: str) -> Any:
    return CliRunner().invoke(coref_benchmark.coref_eval_cli, list(args))


def test_ac3_cli_is_registered_on_the_nlp_cli_group():
    assert "coref-eval" in cli.commands
    assert cli.commands["coref-eval"] is coref_benchmark.coref_eval_cli


def test_ac3_cli_help_lists_its_options():
    result = _invoke("--help")

    assert result.exit_code == 0
    for option in ("--dataset", "--profile", "--top"):
        assert option in result.output


def test_ac3_cli_prints_the_conll_table_and_error_clusters(conll_file: Path, empty_models_dir: Path):
    result = _invoke("--dataset", str(conll_file), "--profile", "hobbs", "--profile", "sieve+hobbs", "--top", "2")

    assert result.exit_code == 0, result.output
    output = result.output
    assert "CoNLL F1" in output
    assert "MUC" in output and "B3" in output and "CEAF-e" in output
    assert "Phenomenon" in output
    lines = output.splitlines()
    assert any(line.startswith("hobbs ") for line in lines)
    assert any(line.startswith("sieve+hobbs ") for line in lines)
    assert output.count("False merges") >= 2
    assert output.count("False splits") >= 2
    assert output.count("trap violations") >= 2
    assert "Skipping profile" not in output


def test_ac3_cli_runs_only_the_selected_profiles(conll_file: Path, empty_models_dir: Path):
    result = _invoke("--dataset", str(conll_file), "--profile", "sieve")

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert any(line.startswith("sieve ") for line in lines)
    assert not any(line.startswith(("hobbs ", "sieve+hobbs ", "hybrid ")) for line in lines)


def test_ac3_cli_rejects_an_unknown_profile(conll_file: Path):
    result = _invoke("--dataset", str(conll_file), "--profile", "telepathy")

    assert result.exit_code != 0
    assert "Traceback" not in result.output


def test_ac3_cli_requires_an_existing_dataset(tmp_path: Path):
    assert _invoke().exit_code != 0
    assert _invoke("--dataset", str(tmp_path / "missing.json")).exit_code != 0


def test_ac3_cli_skips_hybrid_without_coref_pt(conll_file: Path, empty_models_dir: Path):
    result = _invoke("--dataset", str(conll_file), "--profile", "hybrid", "--profile", "hobbs")

    assert result.exit_code == 0, result.output
    skip = [line for line in result.output.splitlines() if "Skipping profile 'hybrid'" in line]
    assert skip and "coref.pt" in skip[0]
    assert not any(line.startswith("hybrid ") for line in result.output.splitlines())
    assert any(line.startswith("hobbs ") for line in result.output.splitlines())


def test_ac3_cli_runs_every_profile_by_default(conll_file: Path, empty_models_dir: Path):
    result = _invoke("--dataset", str(conll_file))

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    for profile in ("hobbs", "sieve", "sieve+hobbs"):
        assert any(line.startswith(f"{profile} ") for line in lines), profile
    assert "Skipping profile 'hybrid'" in result.output


class StubRanker:
    """A ``FastCorefRanker`` stand-in that never links (always below its dummy score) and counts its calls."""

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
        return torch.full((m_dict["emb"].shape[0],), -1.0)

    def no_antecedent_scores(self, m_dict: dict[str, torch.Tensor]) -> torch.Tensor:
        """Story 130: the neural pass compares against each anaphor's own no-antecedent score."""
        return self.dummy_score.expand(m_dict["emb"].shape[0])


def test_ac3_cli_runs_hybrid_with_the_ranker_from_coref_pt(
    monkeypatch: pytest.MonkeyPatch, conll_file: Path, empty_models_dir: Path
):
    empty_models_dir.mkdir(parents=True, exist_ok=True)
    (empty_models_dir / "coref.pt").write_bytes(b"not a real checkpoint")
    ranker = StubRanker()
    loads: list[Any] = []

    def fake_load(cls: type[HybridCorefPipeline], *args: Any, **kwargs: Any) -> HybridCorefPipeline:
        loads.append((args, kwargs))
        return HybridCorefPipeline(ranker=cast(Any, ranker))

    monkeypatch.setattr(coref_benchmark.HybridCorefPipeline, "load", classmethod(fake_load))

    result = _invoke("--dataset", str(conll_file), "--profile", "hybrid")

    assert result.exit_code == 0, result.output
    assert loads, "the CLI did not load the ranker through HybridCorefPipeline.load()"
    assert ranker.calls > 0, "the hybrid profile did not run the neural stage with the loaded ranker"
    assert "Skipping profile" not in result.output
    assert any(line.startswith("hybrid ") for line in result.output.splitlines())


def test_ac3_cli_lists_at_most_top_error_clusters(
    monkeypatch: pytest.MonkeyPatch, conll_file: Path, empty_models_dir: Path
):
    def errors(prefix: str) -> Any:
        def fake(gold: BenchmarkDocument, predicted: Document) -> list[ErrorCluster]:
            return [
                ErrorCluster(document=gold.name, mentions=(f"{prefix}{k}a", f"{prefix}{k}b"), entities=2)
                for k in range(4)
            ]

        return fake

    monkeypatch.setattr(coref_benchmark, "false_merges", errors("MERGE"))
    monkeypatch.setattr(coref_benchmark, "false_splits", errors("SPLIT"))

    result = _invoke("--dataset", str(conll_file), "--profile", "hobbs", "--top", "2")

    assert result.exit_code == 0, result.output
    output = result.output
    assert "MERGE0a" in output and "MERGE0b" in output
    assert "SPLIT0a" in output
    assert f"{DOC_NAME}_000" in output
    # Two documents with four error clusters each, but only the top two are listed per section.
    for hidden in ("MERGE2a", "MERGE3a", "SPLIT2a", "SPLIT3a"):
        assert hidden not in output, hidden


def test_ac3_cli_reports_a_bad_dataset_suffix_without_a_traceback(tmp_path: Path, empty_models_dir: Path):
    path = tmp_path / "dataset.txt"
    path.write_text("not a dataset", encoding="utf-8")

    result = _invoke("--dataset", str(path))

    assert result.exit_code != 0
    assert "Traceback" not in result.output
    assert isinstance(result.exception, SystemExit)
    assert "dataset.txt" in result.output or "suffix" in result.output.lower() or "Error" in result.output


def test_load_dataset_rejects_invalid_json_syntax_with_a_value_error(tmp_path: Path):
    path = tmp_path / "broken.json"
    path.write_text('{"version": 1, "documents": [', encoding="utf-8")

    with pytest.raises(ValueError):
        load_dataset(path)


def test_ac3_cli_reports_invalid_json_without_a_traceback(tmp_path: Path, empty_models_dir: Path):
    path = tmp_path / "broken.json"
    path.write_text('{"version": 1, "documents": [', encoding="utf-8")

    result = _invoke("--dataset", str(path), "--profile", "hobbs")

    assert result.exit_code != 0
    assert "Traceback" not in result.output
    assert isinstance(result.exception, SystemExit)
    assert "broken.json" in result.output


# ====================================================================================================================
# Story 130 AC6: --checkpoint NAME=PATH runs a hybrid profile per ranker checkpoint (v1 and v2)
#
# ``coref_eval_cli`` gains a repeatable ``--checkpoint NAME=PATH``. Each becomes the profile ``hybrid:NAME`` (stages
# ``sieve``, ``neural``, ``hobbs``) run with the ranker from ``HybridCorefPipeline.load(path=PATH).ranker`` (looked
# up through the module-level name ``coref_benchmark.HybridCorefPipeline``); it appears in the CoNLL F1 table, the
# phenomenon table (which has ``nominal_alias`` and ``precision_trap`` rows on the story 116 benchmark) and the error
# sections, next to the ``--profile`` profiles. A value without ``=``, with an empty name, a duplicate name or a
# missing file is a ``click.ClickException``. Without ``--checkpoint`` the CLI behaves as before.
# ====================================================================================================================

BENCHMARK_FIXTURE = Path(__file__).parent / "fixtures" / "coref_benchmark.json"
BENCHMARK_DIM = config.semantic_embedding_dimension


def _save_ranker_checkpoint(path: Path, version: int, seed: int) -> Path:
    """A tiny ranker checkpoint: legacy (no ``feature_version``) for version 1, ``feature_version: 2`` otherwise."""
    from lang3s.nlp.pipeline.coref.ranker import FastCorefRanker

    torch.manual_seed(seed)
    model = cast(Any, FastCorefRanker)(
        embedding_dim=BENCHMARK_DIM, hidden_dim=16, max_distance_bins=10, feature_version=version
    )
    payload: dict[str, Any] = {
        "embedding_dim": BENCHMARK_DIM,
        "hidden_dim": 16,
        "max_distance_bins": 10,
        "model_state_dict": model.state_dict(),
        "example_format": "hybrid-v1",
    }
    if version == 2:
        payload |= {"feature_version": 2, "meta_dim": 16}
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(payload, path)
    return path


def _story_checkpoints(tmp_path: Path) -> dict[str, Path]:
    """The story 129 (legacy, version 1) and story 130 (version 2) checkpoints."""
    return {
        "129": _save_ranker_checkpoint(tmp_path / "ckpt" / "coref-129.pt", version=1, seed=129),
        "130": _save_ranker_checkpoint(tmp_path / "ckpt" / "coref-130.pt", version=2, seed=130),
    }


@pytest.fixture
def load_spy(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, Any]]:
    """Record every ``HybridCorefPipeline.load`` call's ``path`` and the loaded ranker, delegating to the real one."""
    real = HybridCorefPipeline.load.__func__  # type: ignore[attr-defined]
    seen: list[tuple[Any, Any]] = []

    def spy(cls: type[HybridCorefPipeline], *args: Any, **kwargs: Any) -> HybridCorefPipeline:
        pipeline = real(cls, *args, **kwargs)
        seen.append((kwargs.get("path"), pipeline.ranker))
        return pipeline

    monkeypatch.setattr(coref_benchmark.HybridCorefPipeline, "load", classmethod(spy))
    return seen


def _rows(output: str, first: str) -> list[list[str]]:
    return [line.split() for line in output.splitlines() if line.split()[:1] == [first]]


def test_ac6_cli_help_lists_the_checkpoint_option():
    result = _invoke("--help")

    assert result.exit_code == 0
    assert "--checkpoint" in result.output


def test_ac6_cli_reports_conll_f1_for_the_129_and_130_checkpoints_on_the_benchmark(
    empty_models_dir: Path, load_spy: list[tuple[Any, Any]], tmp_path: Path
):
    story_checkpoints = _story_checkpoints(tmp_path)
    result = _invoke(
        "--dataset",
        str(BENCHMARK_FIXTURE),
        "--profile",
        "sieve+hobbs",
        "--checkpoint",
        f"129={story_checkpoints['129']}",
        "--checkpoint",
        f"130={story_checkpoints['130']}",
        "--top",
        "0",
    )

    assert result.exit_code == 0, result.output
    output = result.output
    # Overall CoNLL F1 table: one row per profile, the CoNLL F1 last.
    for profile in ("sieve+hobbs", "hybrid:129", "hybrid:130"):
        rows = _rows(output, profile)
        assert rows, f"no table row for {profile}:\n{output}"
        assert re.fullmatch(r"\d+(\.\d+)?", rows[0][-1]), rows[0]
    # Phenomenon table: the profiles are its columns and nominal_alias / precision_trap are rows with a value each.
    header = _rows(output, "Phenomenon")
    assert header and header[0][1:] == ["sieve+hobbs", "hybrid:129", "hybrid:130"], header
    for phenomenon in ("nominal_alias", "precision_trap"):
        rows = _rows(output, phenomenon)
        assert rows, f"no phenomenon row for {phenomenon}:\n{output}"
        assert len(rows[0]) == 4, rows[0]
        assert all(re.fullmatch(r"\d+(\.\d+)?", value) for value in rows[0][2:]), rows[0]
    assert "Profile 'hybrid:129'" in output
    assert "Profile 'hybrid:130'" in output
    assert "Skipping profile" not in output


def test_ac6_cli_loads_each_checkpoint_from_its_path_with_the_matching_version(
    empty_models_dir: Path, load_spy: list[tuple[Any, Any]], tmp_path: Path
):
    story_checkpoints = _story_checkpoints(tmp_path)
    result = _invoke(
        "--dataset",
        str(BENCHMARK_FIXTURE),
        "--profile",
        "hobbs",
        "--checkpoint",
        f"129={story_checkpoints['129']}",
        "--checkpoint",
        f"130={story_checkpoints['130']}",
        "--top",
        "0",
    )

    assert result.exit_code == 0, result.output
    by_path = {Path(path): ranker for path, ranker in load_spy if path is not None}
    assert set(by_path) == {story_checkpoints["129"], story_checkpoints["130"]}
    assert by_path[story_checkpoints["129"]].feature_version == 1
    assert by_path[story_checkpoints["130"]].feature_version == 2


def test_ac6_cli_checkpoint_profiles_follow_the_selected_profiles_in_option_order(
    conll_file: Path, empty_models_dir: Path, tmp_path: Path
):
    story_checkpoints = _story_checkpoints(tmp_path)
    result = _invoke(
        "--dataset",
        str(conll_file),
        "--profile",
        "hobbs",
        "--checkpoint",
        f"130={story_checkpoints['130']}",
        "--checkpoint",
        f"129={story_checkpoints['129']}",
        "--top",
        "0",
    )

    assert result.exit_code == 0, result.output
    header = _rows(result.output, "Phenomenon")
    assert header and header[0][1:] == ["hobbs", "hybrid:130", "hybrid:129"], header


def test_ac6_cli_with_checkpoints_and_no_profile_runs_the_default_profiles_too(
    conll_file: Path, empty_models_dir: Path, tmp_path: Path
):
    story_checkpoints = _story_checkpoints(tmp_path)
    result = _invoke("--dataset", str(conll_file), "--checkpoint", f"130={story_checkpoints['130']}", "--top", "0")

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    for profile in ("hobbs", "sieve", "sieve+hobbs", "hybrid:130"):
        assert any(line.startswith(f"{profile} ") for line in lines), profile
    assert "Skipping profile 'hybrid'" in result.output


@pytest.mark.parametrize(
    "value",
    ["130", "=", "130:path.pt", "=coref.pt"],
    ids=["no-equals", "empty-name-and-path", "colon", "empty-name"],
)
def test_ac6_cli_rejects_a_malformed_checkpoint_without_a_traceback(
    value: str, conll_file: Path, empty_models_dir: Path
):
    result = _invoke("--dataset", str(conll_file), "--profile", "hobbs", "--checkpoint", value)

    assert result.exit_code != 0
    assert "Traceback" not in result.output
    assert isinstance(result.exception, SystemExit)
    assert "no such option" not in result.output.lower()
    assert "checkpoint" in result.output.lower()


def test_ac6_cli_rejects_a_missing_checkpoint_file_without_a_traceback(
    conll_file: Path, empty_models_dir: Path, tmp_path: Path
):
    missing = tmp_path / "nowhere" / "coref-130.pt"

    result = _invoke("--dataset", str(conll_file), "--profile", "hobbs", "--checkpoint", f"130={missing}")

    assert result.exit_code != 0
    assert "Traceback" not in result.output
    assert isinstance(result.exception, SystemExit)
    assert "no such option" not in result.output.lower()
    assert "coref-130.pt" in result.output


def test_ac6_cli_rejects_a_duplicate_checkpoint_name(conll_file: Path, empty_models_dir: Path, tmp_path: Path):
    story_checkpoints = _story_checkpoints(tmp_path)
    result = _invoke(
        "--dataset",
        str(conll_file),
        "--profile",
        "hobbs",
        "--checkpoint",
        f"130={story_checkpoints['130']}",
        "--checkpoint",
        f"130={story_checkpoints['129']}",
    )

    assert result.exit_code != 0
    assert "Traceback" not in result.output
    assert isinstance(result.exception, SystemExit)
    assert "no such option" not in result.output.lower()
    assert "130" in result.output


def test_ac6_cli_without_checkpoints_runs_no_checkpoint_profile(conll_file: Path, empty_models_dir: Path):
    result = _invoke("--dataset", str(conll_file), "--profile", "hobbs", "--top", "0")

    assert result.exit_code == 0, result.output
    assert "hybrid:" not in result.output
