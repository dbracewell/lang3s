"""Story 144: neural backend ablation in ``coref-eval``.

Tests use fake documents and fake neural backends (no model downloads, no GPU, no real ``fastcoref``).
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from lang3s.nlp import coref_benchmark
from lang3s.nlp.pipeline.coref.eval.benchmark import BenchmarkDocument, ProfileRun, run_profiles
from lang3s.nlp.pipeline.coref.eval.conll_metrics import CorefMetrics, Score
from lang3s.nlp.pipeline.coref.eval.coref_eval import (
    ComparisonReport,
    CorpusEvaluation,
    DocumentEvaluation,
    GoldCluster,
)
from lang3s.nlp.pipeline.coref.sieve_fastcoref import FCOREF_MODEL, LINGMESS_MODEL, FastCorefBackend
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, Text


def _make_doc(name: str = "doc-1", words: list[str] | None = None) -> Document:
    words = words or ["Apple", "grew", ".", "The", "giant", "expanded", "."]
    content = " ".join(words)
    doc = Document(
        id=name,
        title=name,
        text=Text(content=content, start=0, end=len(words), document_id=name, language="en"),
        language="en",
    )
    assert doc.text is not None
    cursor = 0
    for idx, word in enumerate(words):
        end_char = cursor + len(word)
        doc.text.add_annotation(
            content=word,
            start=idx,
            end=idx + 1,
            sentence_index=0,
            type_=AnnotationTypes.TOKEN.value,
            value="NOUN",
            source="test",
            metadata_json={Metadata.START_CHAR: cursor, Metadata.END_CHAR: end_char},
        )
        cursor = end_char + 1
    return doc


def _benchmark_doc(name: str = "doc-1") -> BenchmarkDocument:
    return BenchmarkDocument(
        document=_make_doc(name),
        clusters=[GoldCluster(spans=((0, 1), (3, 5)), phenomena=frozenset({"nominal_alias"}))],
        name=name,
        genre="business_ma",
        negative_pairs=(((0, 1), (1, 2), "same_surname"),),
    )


def _metrics(muc: float, b3: float, ceaf: float) -> CorefMetrics:
    return CorefMetrics(
        muc=Score(precision_num=muc, precision_den=1.0, recall_num=muc, recall_den=1.0),
        b_cubed=Score(precision_num=b3, precision_den=1.0, recall_num=b3, recall_den=1.0),
        ceaf_e=Score(precision_num=ceaf, precision_den=1.0, recall_num=ceaf, recall_den=1.0),
    )


def _evaluation(
    muc: float,
    b3: float,
    ceaf: float,
    by_phenomenon: dict[str, CorefMetrics] | None = None,
) -> CorpusEvaluation:
    metrics = _metrics(muc, b3, ceaf)
    return CorpusEvaluation(
        documents=[DocumentEvaluation(name="doc-1", metrics=metrics, by_phenomenon=by_phenomenon or {})],
        metrics=metrics,
        by_phenomenon=by_phenomenon or {},
    )


class _FakeModel:
    def predict(self, texts: list[list[str]], is_split_into_words: bool = False) -> list[Any]:
        return []


# --------------------------------------------------------------------------------------------------------------------
# AC1 & AC2: ProfileRun timing and run_profiles pluggable backend support
# --------------------------------------------------------------------------------------------------------------------


def test_profile_run_elapsed_seconds_defaults_to_zero() -> None:
    run = ProfileRun(name="sieve+hobbs", documents=[], evaluation=_evaluation(0.5, 0.5, 0.5))
    assert run.elapsed_seconds == 0.0


def test_run_profiles_records_timing_passes_backend_and_deep_copies(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[dict[str, Any]] = []

    class FakePipeline:
        def __init__(
            self,
            ranker: Any = None,
            stages: Collection[str] = (),
            *,
            neural_backend: FastCorefBackend | None = None,
        ) -> None:
            created.append({"ranker": ranker, "stages": set(stages), "neural_backend": neural_backend})

        def run(self, document: Document) -> None:
            assert document.text is not None
            document.text.metadata_json["mutated"] = "yes"

    monkeypatch.setattr("lang3s.nlp.pipeline.coref.eval.benchmark.HybridCorefPipeline", FakePipeline)

    doc = _benchmark_doc()
    backend = FastCorefBackend(model=_FakeModel(), model_name=FCOREF_MODEL)

    runs = run_profiles(
        [doc],
        {"hybrid:f-coref": frozenset({"sieve", "neural", "hobbs"})},
        neural_backend=backend,
    )

    assert created == [
        {
            "ranker": None,
            "stages": {"sieve", "neural", "hobbs"},
            "neural_backend": backend,
        }
    ]
    assert "mutated" not in doc.document.text.metadata_json  # type: ignore[union-attr]
    run = runs["hybrid:f-coref"]
    assert run.documents[0].text.metadata_json["mutated"] == "yes"  # type: ignore[union-attr]
    assert isinstance(run.elapsed_seconds, float)
    assert run.elapsed_seconds >= 0.0


# --------------------------------------------------------------------------------------------------------------------
# AC2 & AC3: ComparisonReport.format_table optional ablation columns
# --------------------------------------------------------------------------------------------------------------------


def test_format_table_unchanged_without_optional_columns() -> None:
    report = ComparisonReport(
        profiles={
            "sieve+hobbs": _evaluation(0.50, 0.50, 0.50),
            "hybrid:f-coref": _evaluation(0.60, 0.60, 0.60),
        }
    )
    table = report.format_table()
    header = table.splitlines()[0]
    assert "Delta" not in header
    assert "Traps" not in header
    assert "Time (s)" not in header


def test_format_table_includes_delta_traps_and_time() -> None:
    report = ComparisonReport(
        profiles={
            "sieve+hobbs": _evaluation(0.50, 0.50, 0.50),
            "hybrid:f-coref": _evaluation(0.62, 0.62, 0.62),
            "hybrid:lingmess": _evaluation(0.45, 0.45, 0.45),
        }
    )
    table = report.format_table(
        baseline="sieve+hobbs",
        trap_counts={"sieve+hobbs": 1, "hybrid:f-coref": 0, "hybrid:lingmess": 3},
        timings={"sieve+hobbs": 0.12, "hybrid:f-coref": 1.34, "hybrid:lingmess": 2.50},
    )
    lines = table.splitlines()
    assert "Delta" in lines[0]
    assert "Traps" in lines[0]
    assert "Time (s)" in lines[0]
    assert "+0.00" in lines[1] or "0.00" in lines[1]
    assert "+12.00" in lines[2]
    assert "-5.00" in lines[3]
    assert "1.34" in lines[2]
    assert "2.50" in lines[3]


def test_format_table_omits_delta_when_baseline_missing() -> None:
    report = ComparisonReport(profiles={"hybrid:f-coref": _evaluation(0.60, 0.60, 0.60)})
    table = report.format_table(
        baseline="sieve+hobbs",
        trap_counts={"hybrid:f-coref": 0},
        timings={"hybrid:f-coref": 0.5},
    )
    header = table.splitlines()[0]
    assert "Delta" not in header
    assert "Traps" in header
    assert "Time (s)" in header


# --------------------------------------------------------------------------------------------------------------------
# AC1, AC2, AC3, AC4, AC5: CLI ablation matrix, phenomenon table, --json-out, errors
# --------------------------------------------------------------------------------------------------------------------


def _stub_cli(
    monkeypatch: pytest.MonkeyPatch,
    docs: list[BenchmarkDocument],
    scores_by_profile: dict[str, tuple[float, float, float, float]],
    phenomena_by_profile: dict[str, dict[str, CorefMetrics]] | None = None,
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    phenomena_by_profile = phenomena_by_profile or {}

    monkeypatch.setattr(coref_benchmark, "load_dataset", lambda _path: docs)
    monkeypatch.setattr(coref_benchmark, "pre_coref_steps", lambda: [])
    monkeypatch.setattr(coref_benchmark, "annotate_parsed", lambda _docs, _steps: None)
    monkeypatch.setattr(coref_benchmark, "trap_violations", lambda _gold, _pred: [])
    monkeypatch.setattr(coref_benchmark, "false_merges", lambda _gold, _pred: [])
    monkeypatch.setattr(coref_benchmark, "false_splits", lambda _gold, _pred: [])

    def fake_run_profiles(
        in_docs: Iterable[BenchmarkDocument],
        profiles: Mapping[str, Collection[str]],
        *,
        ranker: Any = None,
        neural_backend: FastCorefBackend | None = None,
    ) -> dict[str, ProfileRun]:
        doc_list = list(in_docs)
        out: dict[str, ProfileRun] = {}
        for name, stages in profiles.items():
            calls.append(
                {
                    "name": name,
                    "stages": set(stages),
                    "ranker": ranker,
                    "neural_backend": neural_backend,
                }
            )
            muc, b3, ceaf, elapsed = scores_by_profile[name]
            evaluation = _evaluation(muc, b3, ceaf, by_phenomenon=phenomena_by_profile.get(name))
            out[name] = ProfileRun(
                name=name,
                documents=[d.document.model_copy(deep=True) for d in doc_list],
                evaluation=evaluation,
                elapsed_seconds=elapsed,
            )
        return out

    monkeypatch.setattr(coref_benchmark, "run_profiles", fake_run_profiles)
    return calls


def test_cli_runs_ablation_matrix_and_writes_json_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = tmp_path / "bench.json"
    dataset.write_text("{}", encoding="utf-8")
    checkpoint = tmp_path / "ranker.pt"
    checkpoint.write_bytes(b"fake")
    json_out = tmp_path / "reports" / "ablation.json"

    docs = [_benchmark_doc()]
    calls = _stub_cli(
        monkeypatch,
        docs,
        scores_by_profile={
            "sieve+hobbs": (0.50, 0.50, 0.50, 0.10),
            "hybrid:v2": (0.55, 0.55, 0.55, 0.40),
            "hybrid:f-coref": (0.65, 0.65, 0.65, 1.25),
            "hybrid:lingmess": (0.70, 0.70, 0.70, 2.50),
        },
        phenomena_by_profile={
            "sieve+hobbs": {
                "nominal_alias": _metrics(0.20, 0.20, 0.20),
                "precision_trap": _metrics(0.80, 0.80, 0.80),
            },
            "hybrid:f-coref": {
                "nominal_alias": _metrics(0.60, 0.60, 0.60),
                "precision_trap": _metrics(0.90, 0.90, 0.90),
            },
        },
    )

    loaded_models: list[str] = []
    fake_ranker = object()
    monkeypatch.setattr(
        coref_benchmark.HybridCorefPipeline,
        "load",
        classmethod(lambda cls, path=None, **kwargs: type("P", (), {"ranker": fake_ranker})()),
    )

    def fake_backend_load(
        cls: type[FastCorefBackend], model_name: str = FCOREF_MODEL, device: str = "cpu"
    ) -> FastCorefBackend:
        loaded_models.append(model_name)
        return FastCorefBackend(model=_FakeModel(), model_name=model_name)

    monkeypatch.setattr(coref_benchmark.FastCorefBackend, "load", classmethod(fake_backend_load))

    runner = CliRunner()
    result = runner.invoke(
        coref_benchmark.coref_eval_cli,
        [
            "--dataset",
            str(dataset),
            "--profile",
            "sieve+hobbs",
            "--checkpoint",
            f"v2={checkpoint}",
            "--neural",
            "f-coref",
            "--neural",
            "lingmess",
            "--neural",
            "none",
            "--parse-only",
            "--json-out",
            str(json_out),
        ],
    )

    assert result.exit_code == 0, result.output
    assert loaded_models == [FCOREF_MODEL, LINGMESS_MODEL]
    assert [c["name"] for c in calls] == ["sieve+hobbs", "hybrid:v2", "hybrid:f-coref", "hybrid:lingmess"]
    assert "Delta" in result.output
    assert "Traps" in result.output
    assert "Time (s)" in result.output
    assert "nominal_alias" in result.output
    assert "precision_trap" in result.output
    assert "+15.00" in result.output
    assert "+20.00" in result.output

    payload = json.loads(json_out.read_text(encoding="utf-8"))
    assert payload["baseline"] == "sieve+hobbs"
    profiles = payload["profiles"]
    assert list(profiles.keys()) == ["sieve+hobbs", "hybrid:v2", "hybrid:f-coref", "hybrid:lingmess"]
    assert profiles["sieve+hobbs"]["delta_conll_f1"] == pytest.approx(0.0)
    assert profiles["hybrid:f-coref"]["delta_conll_f1"] == pytest.approx(0.15)
    assert profiles["hybrid:lingmess"]["elapsed_seconds"] == pytest.approx(2.50)
    assert profiles["hybrid:f-coref"]["trap_violations"] == 0
    assert profiles["hybrid:f-coref"]["muc"]["f1"] == pytest.approx(0.65)
    assert profiles["hybrid:f-coref"]["by_phenomenon"]["nominal_alias"]["conll_f1"] == pytest.approx(0.60)


def test_cli_json_out_null_baseline_without_sieve_hobbs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = tmp_path / "bench.json"
    dataset.write_text("{}", encoding="utf-8")
    json_out = tmp_path / "ablation.json"

    _stub_cli(
        monkeypatch,
        [_benchmark_doc()],
        scores_by_profile={
            "sieve": (0.40, 0.40, 0.40, 0.10),
            "hybrid:f-coref": (0.60, 0.60, 0.60, 0.80),
        },
    )
    monkeypatch.setattr(
        coref_benchmark.FastCorefBackend,
        "load",
        classmethod(lambda cls, model_name=FCOREF_MODEL, device="cpu": FastCorefBackend(_FakeModel(), model_name)),
    )

    runner = CliRunner()
    result = runner.invoke(
        coref_benchmark.coref_eval_cli,
        [
            "--dataset",
            str(dataset),
            "--profile",
            "sieve",
            "--neural",
            "f-coref",
            "--parse-only",
            "--json-out",
            str(json_out),
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(json_out.read_text(encoding="utf-8"))
    assert payload["baseline"] is None
    assert payload["profiles"]["sieve"]["delta_conll_f1"] is None
    assert payload["profiles"]["hybrid:f-coref"]["delta_conll_f1"] is None


def test_cli_rejects_unknown_neural_backend(tmp_path: Path) -> None:
    dataset = tmp_path / "bench.json"
    dataset.write_text("{}", encoding="utf-8")

    runner = CliRunner()
    result = runner.invoke(
        coref_benchmark.coref_eval_cli,
        ["--dataset", str(dataset), "--neural", "maverick"],
    )

    assert result.exit_code != 0
    assert "f-coref" in result.output
    assert "lingmess" in result.output
    assert "none" in result.output


def test_cli_missing_fastcoref_raises_clear_click_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = tmp_path / "bench.json"
    dataset.write_text("{}", encoding="utf-8")
    _stub_cli(monkeypatch, [_benchmark_doc()], scores_by_profile={"sieve+hobbs": (0.5, 0.5, 0.5, 0.1)})

    def fail_load(cls: type[FastCorefBackend], model_name: str = FCOREF_MODEL, device: str = "cpu") -> Any:
        raise ImportError(
            "The 'fastcoref' package is required for the fastcoref neural coreference backend. "
            "Install the optional extra 'lang3s-nlp[fastcoref]'."
        )

    monkeypatch.setattr(coref_benchmark.FastCorefBackend, "load", classmethod(fail_load))

    runner = CliRunner()
    result = runner.invoke(
        coref_benchmark.coref_eval_cli,
        ["--dataset", str(dataset), "--profile", "sieve+hobbs", "--neural", "f-coref", "--parse-only"],
    )

    assert result.exit_code != 0
    assert "fastcoref" in result.output
    assert "lang3s-nlp[fastcoref]" in result.output
