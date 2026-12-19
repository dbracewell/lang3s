"""Story 135 (AC1, AC2, AC3): the coref ranker has one public module, ``lang3s.nlp.pipeline.coref.ranker``.

Interface under test (approved design):

- ``ranker`` (renamed from ``_coref_ranker``) defines ``FastCorefRanker``, ``create_coref_mention``, ``MASK_SCORE``,
  ``GENDER_ANIMACY_MAP``, the pair helpers ``is_ranker_mention``, ``candidate_start``, ``CandidatePairs`` and
  ``build_candidate_pairs`` (moved out of ``_indoc_coref``), ``load_ranker`` and
  ``RANKER_FEATURE_KEYS = ("pos_idx", "ner_idx", "gender_idx")``. The package ``__init__`` keeps re-exporting them.
- ``load_ranker(path, device="cpu") -> FastCorefRanker | None``: ``None`` for a missing path; otherwise a ranker in eval
  mode built from ``embedding_dim``, ``hidden_dim``, ``max_distance_bins`` and ``model_state_dict`` (with
  ``meta_dim``, default 16, and ``feature_version``, default 1), warning when the checkpoint has no
  ``example_format``.
- ``HybridCorefPipeline.load`` and ``InDocumentCoref.load_coref_model`` load through ``load_ranker`` (looked up in
  ``_hybrid`` and ``_indoc_coref``). ``load_coref_model`` raises ``FileNotFoundError`` when ``load_ranker`` returns
  ``None`` and keeps raising ``ValueError`` for a ``feature_version`` other than 1.
- ``build_candidate_pairs``, ``FastCorefRanker._stack`` and ``_neural_examples.FEATURE_KEYS`` (which
  ``neural_semantic_pass`` batches with) use ``RANKER_FEATURE_KEYS``; no other literal copy of the three keys remains in
  the coref package.

``ranker`` is imported inside each test so its absence fails each test, not collection. Rankers are tiny in-memory
``FastCorefRanker`` instances and checkpoints are written under ``tmp_path``: no model download, no GPU.
"""

from __future__ import annotations

import ast
import importlib
import logging
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
import torch

import lang3s.nlp.pipeline.coref as coref
from lang3s.core import config
from lang3s.nlp.schema import AnnotationTypes

RANKER_MODULE = "lang3s.nlp.pipeline.coref.ranker"
COREF_DIR = Path(coref.__file__).resolve().parent
EMB = 8
NEUT = 3

PUBLIC_NAMES = (
    "FastCorefRanker",
    "create_coref_mention",
    "MASK_SCORE",
    "GENDER_ANIMACY_MAP",
    "is_ranker_mention",
    "candidate_start",
    "CandidatePairs",
    "build_candidate_pairs",
    "load_ranker",
)
PAIR_HELPERS = ("is_ranker_mention", "candidate_start", "CandidatePairs", "build_candidate_pairs")
DEFINED_HERE = ("FastCorefRanker", "create_coref_mention", *PAIR_HELPERS, "load_ranker")


def _ranker_module() -> Any:
    return importlib.import_module(RANKER_MODULE)


def _small_ranker(version: int, seed: int = 0, **kwargs: Any) -> Any:
    torch.manual_seed(seed)
    params: dict[str, Any] = {"embedding_dim": EMB, "hidden_dim": 16, "max_distance_bins": 10}
    params.update(kwargs)
    model = cast(Any, coref.FastCorefRanker)(**params, feature_version=version)
    model.eval()
    return model


def _save(path: Path, model: Any, **extra: Any) -> dict[str, torch.Tensor]:
    state = {k: v.detach().clone() for k, v in model.state_dict().items()}
    payload = {
        "embedding_dim": model.embedding_dim,
        "hidden_dim": model.hidden_dim,
        "max_distance_bins": model.max_distance_bins,
        "model_state_dict": state,
        **extra,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(payload, path)
    return state


def _assert_state(model: Any, saved: dict[str, torch.Tensor]) -> None:
    loaded = model.state_dict()
    assert set(loaded) == set(saved)
    for key, tensor in saved.items():
        assert torch.equal(loaded[key], tensor), key


def _batch(n: int, seed: int = 0) -> dict[str, torch.Tensor]:
    gen = torch.Generator().manual_seed(seed)
    return {
        "emb": torch.randn(n, EMB, generator=gen),
        "head_emb": torch.randn(n, EMB, generator=gen),
        "pos_idx": torch.tensor([8, 12, 11, 8][:n], dtype=torch.long),
        "ner_idx": torch.tensor([2, 1, 0, 3][:n], dtype=torch.long),
        "gender_idx": torch.full((n,), NEUT, dtype=torch.long),
        "det_idx": torch.tensor([2, 1, 0, 5][:n], dtype=torch.long),
        "number_idx": torch.tensor([1, 1, 2, 0][:n], dtype=torch.long),
    }


def _scores(model: Any) -> tuple[torch.Tensor, torch.Tensor]:
    m, c = _batch(4, seed=1), _batch(4, seed=2)
    distances = torch.tensor([0, 1, 2, 9], dtype=torch.long)
    with torch.no_grad():
        return model.batch_predict(m, c, distances), model.no_antecedent_scores(m)


def _warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno >= logging.WARNING]


@pytest.fixture
def models_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(config, "root_dir", tmp_path / "root")
    config.models_dir.mkdir(parents=True, exist_ok=True)
    return config.models_dir


class _Spy:
    """Records each ``load_ranker`` call as ``(Path(path), device)`` and returns ``result`` (or calls ``wrapped``)."""

    def __init__(self, result: Any = None, wrapped: Any = None) -> None:
        self.calls: list[tuple[Path, str]] = []
        self.result = result
        self.wrapped = wrapped

    def __call__(self, path: Any, device: str = "cpu") -> Any:
        self.calls.append((Path(path), device))
        if self.wrapped is not None:
            return self.wrapped(path, device)
        return self.result


# ====================================================================================================================
# AC1: one public ranker module
# ====================================================================================================================


@pytest.mark.parametrize("name", [*PUBLIC_NAMES, "RANKER_FEATURE_KEYS"])
def test_ac1_ranker_module_exposes_the_public_name(name: str):
    ranker = _ranker_module()

    assert hasattr(ranker, name), name


@pytest.mark.parametrize("name", DEFINED_HERE)
def test_ac1_ranker_module_defines_the_function_or_class_itself(name: str):
    ranker = _ranker_module()

    assert getattr(ranker, name).__module__ == RANKER_MODULE


@pytest.mark.parametrize("name", [n for n in PUBLIC_NAMES if n != "load_ranker"])
def test_ac1_package_reexports_are_the_ranker_objects(name: str):
    ranker = _ranker_module()

    assert getattr(coref, name) is getattr(ranker, name)
    assert name in coref.__all__


def test_ac1_private_coref_ranker_module_no_longer_exists():
    assert not (COREF_DIR / "_coref_ranker.py").exists()
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("lang3s.nlp.pipeline.coref._coref_ranker")


def test_ac1_indoc_coref_no_longer_defines_the_pair_helpers():
    tree = ast.parse((COREF_DIR / "_indoc_coref.py").read_text(encoding="utf-8"))
    defined = {
        node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }

    assert defined.isdisjoint(PAIR_HELPERS), sorted(defined & set(PAIR_HELPERS))


def test_ac1_no_coref_module_imports_the_old_private_module():
    offenders = [
        path.name
        for path in COREF_DIR.glob("*.py")
        if re.search(r"\b_coref_ranker\b", path.read_text(encoding="utf-8"))
    ]

    assert offenders == []


# ====================================================================================================================
# AC2: load_ranker
# ====================================================================================================================


def test_ac2_load_ranker_returns_none_for_a_missing_path(tmp_path: Path):
    ranker = _ranker_module()

    assert ranker.load_ranker(tmp_path / "missing.pt") is None
    assert ranker.load_ranker(tmp_path / "missing.pt", "cpu") is None
    assert not (tmp_path / "missing.pt").exists()


def test_ac2_load_ranker_builds_an_eval_mode_ranker_from_a_version_2_checkpoint(tmp_path: Path):
    ranker = _ranker_module()
    source = _small_ranker(2, seed=3)
    path = tmp_path / "coref.pt"
    saved = _save(path, source, feature_version=2, meta_dim=16, example_format="hybrid-v1")

    loaded = ranker.load_ranker(path, "cpu")

    assert isinstance(loaded, ranker.FastCorefRanker)
    assert loaded.training is False
    assert all(not module.training for module in loaded.modules())
    assert loaded.embedding_dim == EMB
    assert loaded.hidden_dim == 16
    assert loaded.max_distance_bins == 10
    assert loaded.meta_dim == 16
    assert loaded.feature_version == 2
    _assert_state(loaded, saved)


def test_ac2_load_ranker_device_defaults_to_cpu(tmp_path: Path):
    ranker = _ranker_module()
    path = tmp_path / "coref.pt"
    saved = _save(path, _small_ranker(2, seed=3), feature_version=2, meta_dim=16, example_format="hybrid-v1")

    loaded = ranker.load_ranker(path)

    assert loaded is not None
    assert loaded.device == "cpu"
    _assert_state(loaded, saved)


def test_ac2_load_ranker_scores_a_fixed_batch_like_the_ranker_that_wrote_it(tmp_path: Path):
    ranker = _ranker_module()
    source = _small_ranker(2, seed=9)
    path = tmp_path / "coref.pt"
    _save(path, source, feature_version=2, meta_dim=16, example_format="hybrid-v1")

    loaded = ranker.load_ranker(path, "cpu")

    expected_pairs, expected_none = _scores(source)
    pairs, none = _scores(loaded)
    assert torch.equal(pairs, expected_pairs)
    assert torch.equal(none, expected_none)


def test_ac2_load_ranker_reads_the_checkpoints_meta_dim(tmp_path: Path):
    ranker = _ranker_module()
    path = tmp_path / "coref.pt"
    saved = _save(path, _small_ranker(2, seed=4, meta_dim=8), feature_version=2, meta_dim=8, example_format="hybrid-v1")

    loaded = ranker.load_ranker(path, "cpu")

    assert loaded.meta_dim == 8
    _assert_state(loaded, saved)


def test_ac2_load_ranker_of_a_legacy_checkpoint_builds_version_1_with_meta_dim_16(tmp_path: Path):
    ranker = _ranker_module()
    path = tmp_path / "coref.pt"
    saved = _save(path, _small_ranker(1, seed=5))

    loaded = ranker.load_ranker(path, "cpu")

    assert loaded.feature_version == 1
    assert loaded.meta_dim == 16
    assert loaded.training is False
    _assert_state(loaded, saved)


def test_ac2_load_ranker_accepts_a_string_path(tmp_path: Path):
    ranker = _ranker_module()
    path = tmp_path / "coref.pt"
    saved = _save(path, _small_ranker(2, seed=3), feature_version=2, meta_dim=16, example_format="hybrid-v1")

    loaded = ranker.load_ranker(str(path), "cpu")

    _assert_state(loaded, saved)


def test_ac2_load_ranker_warns_when_the_checkpoint_has_no_example_format(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    ranker = _ranker_module()
    caplog.set_level(logging.DEBUG)
    path = tmp_path / "coref.pt"
    _save(path, _small_ranker(1, seed=5))

    loaded = ranker.load_ranker(path, "cpu")

    assert loaded is not None
    assert any("example_format" in r.getMessage() for r in _warnings(caplog))


def test_ac2_load_ranker_does_not_warn_for_a_hybrid_checkpoint(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    ranker = _ranker_module()
    caplog.set_level(logging.DEBUG)
    path = tmp_path / "coref.pt"
    _save(path, _small_ranker(2, seed=3), feature_version=2, meta_dim=16, example_format="hybrid-v1")

    ranker.load_ranker(path, "cpu")

    assert _warnings(caplog) == []


# --------------------------------------------------------------------------------------------------------------------
# AC2: HybridCorefPipeline.load goes through load_ranker
# --------------------------------------------------------------------------------------------------------------------


def test_ac2_hybrid_load_returns_the_ranker_load_ranker_built(
    monkeypatch: pytest.MonkeyPatch, models_dir: Path, tmp_path: Path
):
    from lang3s.nlp.pipeline.coref import _hybrid

    _ranker_module()
    built = _small_ranker(2, seed=1)
    spy = _Spy(result=built)
    monkeypatch.setattr(_hybrid, "load_ranker", spy, raising=False)
    path = tmp_path / "elsewhere" / "coref.pt"
    _save(path, _small_ranker(2, seed=2), feature_version=2, meta_dim=16, example_format="hybrid-v1")

    pipeline = _hybrid.HybridCorefPipeline.load(device="cpu", path=path)

    assert spy.calls == [(path, "cpu")]
    assert pipeline.ranker is built
    assert "neural" in pipeline.stages


def test_ac2_hybrid_load_passes_the_default_models_dir_path_to_load_ranker(
    monkeypatch: pytest.MonkeyPatch, models_dir: Path
):
    from lang3s.nlp.pipeline.coref import _hybrid

    _ranker_module()
    spy = _Spy(result=_small_ranker(2, seed=1))
    monkeypatch.setattr(_hybrid, "load_ranker", spy, raising=False)
    _save(models_dir / "coref.pt", _small_ranker(2, seed=2), feature_version=2, meta_dim=16, example_format="hybrid-v1")

    _hybrid.HybridCorefPipeline.load()

    assert spy.calls == [(models_dir / "coref.pt", "cpu")]


def test_ac2_hybrid_load_without_a_checkpoint_warns_and_runs_only_deterministic_stages(
    monkeypatch: pytest.MonkeyPatch, models_dir: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    from lang3s.nlp.pipeline.coref import _hybrid

    ranker = _ranker_module()
    caplog.set_level(logging.DEBUG)
    spy = _Spy(wrapped=ranker.load_ranker)
    monkeypatch.setattr(_hybrid, "load_ranker", spy, raising=False)
    missing = tmp_path / "missing.pt"

    pipeline = _hybrid.HybridCorefPipeline.load(path=missing)

    assert spy.calls == [(missing, "cpu")]
    assert pipeline.ranker is None
    assert pipeline.stages == ("sieve", "hobbs")
    assert _warnings(caplog)


# --------------------------------------------------------------------------------------------------------------------
# AC2: InDocumentCoref.load_coref_model goes through load_ranker
# --------------------------------------------------------------------------------------------------------------------


def test_ac2_load_coref_model_uses_the_ranker_load_ranker_built(monkeypatch: pytest.MonkeyPatch, models_dir: Path):
    from lang3s.nlp.pipeline.coref import _indoc_coref

    _ranker_module()
    built = _small_ranker(1, seed=1)
    spy = _Spy(result=built)
    monkeypatch.setattr(_indoc_coref, "load_ranker", spy, raising=False)
    _save(models_dir / "coref.pt", _small_ranker(1, seed=2))

    loaded = _indoc_coref.InDocumentCoref.load_coref_model(device="cpu")

    assert spy.calls == [(models_dir / "coref.pt", "cpu")]
    assert loaded._model is built  # pyright: ignore[reportPrivateUsage]


def test_ac2_load_coref_model_raises_file_not_found_when_load_ranker_returns_none(
    monkeypatch: pytest.MonkeyPatch, models_dir: Path
):
    from lang3s.nlp.pipeline.coref import _indoc_coref

    _ranker_module()
    spy = _Spy(result=None)
    monkeypatch.setattr(_indoc_coref, "load_ranker", spy, raising=False)
    # A readable checkpoint is on disk, so only a load through load_ranker sees "missing".
    _save(models_dir / "coref.pt", _small_ranker(1, seed=2))

    with pytest.raises(FileNotFoundError):
        _indoc_coref.InDocumentCoref.load_coref_model()

    assert spy.calls == [(models_dir / "coref.pt", "cpu")]


def test_ac2_load_coref_model_without_a_checkpoint_raises_file_not_found(models_dir: Path):
    from lang3s.nlp.pipeline.coref import _indoc_coref

    _ranker_module()
    assert not (models_dir / "coref.pt").exists()

    with pytest.raises(FileNotFoundError):
        _indoc_coref.InDocumentCoref.load_coref_model()


def test_ac2_load_coref_model_refuses_a_version_2_ranker_from_load_ranker(
    monkeypatch: pytest.MonkeyPatch, models_dir: Path, caplog: pytest.LogCaptureFixture
):
    from lang3s.nlp.pipeline.coref import _indoc_coref

    _ranker_module()
    caplog.set_level(logging.DEBUG)
    spy = _Spy(result=_small_ranker(2, seed=1))
    monkeypatch.setattr(_indoc_coref, "load_ranker", spy, raising=False)
    # The file on disk is a valid version-1 checkpoint: the refusal must come from the ranker load_ranker returned.
    _save(models_dir / "coref.pt", _small_ranker(1, seed=2))

    with pytest.raises(ValueError):
        _indoc_coref.InDocumentCoref.load_coref_model()

    assert spy.calls == [(models_dir / "coref.pt", "cpu")]
    assert _warnings(caplog)


# ====================================================================================================================
# AC3: the ranker's feature keys are defined once
# ====================================================================================================================


def test_ac3_ranker_feature_keys_constant():
    ranker = _ranker_module()

    assert ranker.RANKER_FEATURE_KEYS == ("pos_idx", "ner_idx", "gender_idx")


def test_ac3_build_candidate_pairs_batches_hold_the_ranker_feature_keys():
    ranker = _ranker_module()
    mentions = [SimpleNamespace(type_=AnnotationTypes.ENTITY) for _ in range(3)]
    features = [
        {
            "emb": torch.full((EMB,), float(i)),
            "pos_idx": 8,
            "ner_idx": 2,
            "gender_idx": NEUT,
            "det_idx": 2,
            "number_idx": 1,
        }
        for i in range(3)
    ]

    pairs = ranker.build_candidate_pairs(cast(Any, mentions), features, max_antecedents=50, max_distance_bins=10)

    assert isinstance(pairs, ranker.CandidatePairs)
    assert set(pairs.mention_batch) == {"emb", *ranker.RANKER_FEATURE_KEYS}
    assert set(pairs.candidate_batch) == {"emb", *ranker.RANKER_FEATURE_KEYS}


def test_ac3_neural_example_feature_keys_extend_the_ranker_feature_keys():
    from lang3s.nlp.pipeline.coref import _neural_examples

    ranker = _ranker_module()

    assert _neural_examples.FEATURE_KEYS == (*ranker.RANKER_FEATURE_KEYS, "det_idx", "number_idx")
    assert "RANKER_FEATURE_KEYS" in (COREF_DIR / "_neural_examples.py").read_text(encoding="utf-8")


def test_ac3_neural_semantic_pass_batches_through_the_shared_feature_keys():
    from lang3s.nlp.pipeline.coref import _sieve_neural

    source = (COREF_DIR / "_sieve_neural.py").read_text(encoding="utf-8")

    assert "batch_anaphor_examples" in source
    assert not re.search(r"[\"']pos_idx[\"']", source), "neural_semantic_pass must not spell out the feature keys"
    assert _sieve_neural.neural_semantic_pass is coref.neural_semantic_pass


_KEYS = ("pos_idx", "ner_idx", "gender_idx")


def _literal_key_tuples(source: str) -> int:
    """Count tuple, list and set literals in ``source`` that spell out the three ranker feature keys in order."""
    count = 0
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            values = [e.value if isinstance(e, ast.Constant) else None for e in node.elts]
            if any(tuple(values[i : i + 3]) == _KEYS for i in range(len(values) - 2)):
                count += 1
    return count


def test_ac3_the_three_feature_keys_are_spelled_out_only_once_in_ranker():
    hits = {path.name: _literal_key_tuples(path.read_text(encoding="utf-8")) for path in sorted(COREF_DIR.glob("*.py"))}
    hits = {name: count for name, count in hits.items() if count}

    assert hits == {"ranker.py": 1}
