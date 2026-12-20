"""Story 143: pluggable ``fastcoref`` backend for the ``neural`` stage of ``HybridCorefPipeline``.

Tests use a fake ``fastcoref`` model (no model downloads, no GPU, no real ``fastcoref`` package required).
"""

from __future__ import annotations

import builtins
import json
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.coref.sieve_fastcoref import (
    FCOREF_MODEL,
    LINGMESS_MODEL,
    FastCorefBackend,
    fastcoref_neural_pass,
)
from lang3s.nlp.pipeline.coref.sieve_mentions import SieveMention
from lang3s.nlp.pipeline.coref.sieve_state import CorefState
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, Text, TextAnnotation

Span = tuple[int, int]

_LEAK_SCRIPT = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
watched = json.loads(sys.argv[2])
print("@@RESULT@@" + json.dumps([m for m in watched if m in sys.modules]))
"""


def _leaked_modules(module: str, watched: list[str], tmp_path: Path) -> list[str]:
    env = dict(os.environ)
    env.pop("LANG3S_ENV_FILE", None)
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    workdir = tmp_path / "cwd"
    workdir.mkdir(exist_ok=True)
    proc = subprocess.run(
        [sys.executable, "-c", _LEAK_SCRIPT, module, json.dumps(watched)],
        capture_output=True,
        text=True,
        env=env,
        cwd=workdir,
        timeout=600,
    )
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@RESULT@@")]
    assert proc.returncode == 0 and marker, (
        f"import of {module} failed (exit {proc.returncode}):\n"
        f"--- stdout ---\n{proc.stdout[-2000:]}\n--- stderr ---\n{proc.stderr[-4000:]}"
    )
    return json.loads(marker[-1].removeprefix("@@RESULT@@"))


class _FakePrediction:
    def __init__(self, clusters: list[list[Span]]) -> None:
        self._clusters = clusters
        self.calls: list[bool] = []

    def get_clusters(self, as_strings: bool = True) -> list[list[Span]]:
        self.calls.append(as_strings)
        return self._clusters


class _FakeFastCorefModel:
    def __init__(self, clusters: list[list[Span]]) -> None:
        self.clusters = clusters
        self.predict_calls: list[dict[str, Any]] = []
        self.predictions: list[_FakePrediction] = []

    def predict(self, texts: list[list[str]], is_split_into_words: bool = False) -> list[_FakePrediction]:
        self.predict_calls.append({"texts": texts, "is_split_into_words": is_split_into_words})
        pred = _FakePrediction(self.clusters)
        self.predictions.append(pred)
        return [pred]


def _make_document(words: list[str]) -> Document:
    content = " ".join(words)
    doc = Document(
        id="doc-1",
        title="Test",
        text=Text(content=content, start=0, end=len(words), document_id="doc-1", language="en"),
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


def _token(document: Document, index: int) -> TextAnnotation:
    assert document.text is not None
    return document.text.tokens[index]


def _mention(
    index: int,
    start: int,
    end: int,
    text: str,
    *,
    head: TextAnnotation | None = None,
    sentence_index: int = 0,
    is_pronoun: bool = False,
    is_proper: bool = False,
    is_entity: bool = False,
    genders: frozenset[str] = frozenset(),
    numbers: frozenset[str] = frozenset(),
    animacies: frozenset[str] = frozenset(),
    ner_types: frozenset[str] = frozenset(),
) -> SieveMention:
    return SieveMention(
        index=index,
        start=start,
        end=end,
        sentence_index=sentence_index,
        text=text,
        head=head,
        is_pronoun=is_pronoun,
        is_proper=is_proper,
        is_entity=is_entity,
        genders=genders,
        numbers=numbers,
        animacies=animacies,
        ner_types=ner_types,
    )


def _same_cluster(state: CorefState, i: int, j: int) -> bool:
    return state.find(i) == state.find(j)


# --------------------------------------------------------------------------------------------------------------------
# AC1: Lazy import (neither fastcoref nor torch loaded on import)
# --------------------------------------------------------------------------------------------------------------------


def test_coref_package_and_adapter_import_without_fastcoref_or_torch(tmp_path: Path) -> None:
    leaked = _leaked_modules(
        "lang3s.nlp.pipeline.coref",
        ["fastcoref", "torch"],
        tmp_path,
    )
    assert leaked == [], f"importing lang3s.nlp.pipeline.coref loaded: {leaked}"

    leaked_adapter = _leaked_modules(
        "lang3s.nlp.pipeline.coref.sieve_fastcoref",
        ["fastcoref", "torch"],
        tmp_path,
    )
    assert leaked_adapter == [], f"importing sieve_fastcoref loaded: {leaked_adapter}"


# --------------------------------------------------------------------------------------------------------------------
# AC5: Missing optional package error & AC4: model selection
# --------------------------------------------------------------------------------------------------------------------


def test_load_raises_clear_error_when_fastcoref_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "fastcoref" or name.startswith("fastcoref."):
            raise ModuleNotFoundError("No module named 'fastcoref'", name="fastcoref")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "fastcoref", raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)

    with pytest.raises(ImportError) as exc_info:
        FastCorefBackend.load(FCOREF_MODEL)

    assert type(exc_info.value) is not ModuleNotFoundError
    message = str(exc_info.value)
    assert "fastcoref" in message
    assert "required dependency" in message
    assert "lang3s-nlp" in message


def test_load_selects_fcoref_and_lingmess_models(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[tuple[str, str, str]] = []

    class FakeFCoref:
        def __init__(self, model_name_or_path: str = FCOREF_MODEL, device: str = "cpu") -> None:
            created.append(("FCoref", model_name_or_path, device))

    class FakeLingMess:
        def __init__(self, model_name_or_path: str = LINGMESS_MODEL, device: str = "cpu") -> None:
            created.append(("LingMessCoref", model_name_or_path, device))

    fake_module = types.ModuleType("fastcoref")
    fake_module.FCoref = FakeFCoref  # type: ignore[attr-defined]
    fake_module.LingMessCoref = FakeLingMess  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fastcoref", fake_module)

    fcoref = FastCorefBackend.load(FCOREF_MODEL, device="cpu")
    lingmess = FastCorefBackend.load(LINGMESS_MODEL, device="cuda:0")

    assert fcoref.model_name == FCOREF_MODEL
    assert lingmess.model_name == LINGMESS_MODEL
    assert created == [
        ("FCoref", FCOREF_MODEL, "cpu"),
        ("LingMessCoref", LINGMESS_MODEL, "cuda:0"),
    ]


def test_load_rejects_unknown_model_name() -> None:
    with pytest.raises(ValueError, match="biu-nlp/f-coref"):
        FastCorefBackend.load("unknown/model")


# --------------------------------------------------------------------------------------------------------------------
# AC2: Pre-tokenized words & span-to-mention alignment (exact and head fallback)
# --------------------------------------------------------------------------------------------------------------------


def test_predicts_with_pretokenized_words_and_exact_span_alignment() -> None:
    words = ["Apple", "announced", "earnings", ".", "The", "tech", "giant", "grew", "."]
    doc = _make_document(words)
    mentions = [
        _mention(0, 0, 1, "Apple", head=_token(doc, 0), is_proper=True, is_entity=True),
        _mention(1, 4, 7, "The tech giant", head=_token(doc, 6)),
    ]
    state = CorefState(mentions)
    fake_model = _FakeFastCorefModel(clusters=[[(0, 1), (4, 7)]])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    fastcoref_neural_pass(state, doc, backend)

    assert fake_model.predict_calls == [{"texts": [words], "is_split_into_words": True}]
    assert fake_model.predictions[0].calls == [False]
    assert _same_cluster(state, 0, 1)


def test_falls_back_to_head_token_index_when_span_differs() -> None:
    words = ["Apple", "rose", ".", "The", "big", "tech", "giant", "won", "."]
    doc = _make_document(words)
    # Mention spans (4, 7) "big tech giant" with head at token 6 ("giant"),
    # while fastcoref returns (3, 7) "The big tech giant".
    mentions = [
        _mention(0, 0, 1, "Apple", head=_token(doc, 0), is_proper=True),
        _mention(1, 4, 7, "big tech giant", head=_token(doc, 6)),
    ]
    state = CorefState(mentions)
    fake_model = _FakeFastCorefModel(clusters=[[(0, 1), (3, 7)]])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    fastcoref_neural_pass(state, doc, backend)

    assert _same_cluster(state, 0, 1)


def test_unmatched_spans_are_ignored() -> None:
    words = ["Apple", "rose", ".", "Today", "it", "fell", "."]
    doc = _make_document(words)
    mentions = [
        _mention(0, 0, 1, "Apple", head=_token(doc, 0), is_proper=True),
    ]
    state = CorefState(mentions)
    fake_model = _FakeFastCorefModel(clusters=[[(0, 1), (5, 7)]])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    fastcoref_neural_pass(state, doc, backend)

    assert len(state.clusters()) == 1


def test_none_document_text_is_noop() -> None:
    doc = Document.model_construct(id="empty", title="Empty", text=None, language="en")
    state = CorefState([])
    fake_model = _FakeFastCorefModel(clusters=[[(0, 1), (2, 3)]])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    fastcoref_neural_pass(state, doc, backend)

    assert fake_model.predict_calls == []


# --------------------------------------------------------------------------------------------------------------------
# AC3: Skip pronouns & ambiguous surnames, singleton-only merging, CorefState.can_merge guards
# --------------------------------------------------------------------------------------------------------------------


def test_skips_pronouns() -> None:
    words = ["Apple", "rose", ".", "It", "grew", ".", "The", "company", "expanded", "."]
    doc = _make_document(words)
    mentions = [
        _mention(0, 0, 1, "Apple", head=_token(doc, 0), is_proper=True),
        _mention(1, 3, 4, "It", head=_token(doc, 3), is_pronoun=True),
        _mention(2, 6, 8, "The company", head=_token(doc, 7)),
    ]
    state = CorefState(mentions)
    fake_model = _FakeFastCorefModel(clusters=[[(0, 1), (3, 4), (6, 8)]])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    fastcoref_neural_pass(state, doc, backend)

    assert not _same_cluster(state, 0, 1)
    assert _same_cluster(state, 0, 2)


def test_skips_ambiguous_surname() -> None:
    words = ["John", "Smith", "and", "Mary", "Smith", "met", "Coach", "Smith", "."]
    doc = _make_document(words)
    mentions = [
        _mention(
            0,
            0,
            2,
            "John Smith",
            head=_token(doc, 1),
            is_proper=True,
            is_entity=True,
            ner_types=frozenset({"PERSON"}),
        ),
        _mention(
            1,
            3,
            5,
            "Mary Smith",
            head=_token(doc, 4),
            is_proper=True,
            is_entity=True,
            ner_types=frozenset({"PERSON"}),
        ),
        _mention(
            2,
            6,
            8,
            "Coach Smith",
            head=_token(doc, 7),
            is_proper=True,
        ),
    ]
    state = CorefState(mentions)
    fake_model = _FakeFastCorefModel(clusters=[[(0, 2), (6, 8)]])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    fastcoref_neural_pass(state, doc, backend)

    assert not _same_cluster(state, 0, 2)
    assert not _same_cluster(state, 1, 2)


def test_merges_only_singleton_mentions_into_compatible_clusters() -> None:
    words = ["Alpha", "Beta", "Gamma", "Delta"]
    doc = _make_document(words)
    mentions = [
        _mention(0, 0, 1, "Alpha", head=_token(doc, 0), is_proper=True),
        _mention(1, 1, 2, "Beta", head=_token(doc, 1), is_proper=True),
        _mention(2, 2, 3, "Gamma", head=_token(doc, 2), is_proper=True),
        _mention(3, 3, 4, "Delta", head=_token(doc, 3), is_proper=True),
    ]
    state = CorefState(mentions)
    # Pre-merge (0, 1) so mention 1 is already in a multi-mention cluster.
    assert state.merge(0, 1)
    # Pre-merge (2, 3) so mention 2 is also non-singleton.
    assert state.merge(2, 3)

    fake_model = _FakeFastCorefModel(clusters=[[(0, 1), (2, 3)]])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    fastcoref_neural_pass(state, doc, backend)

    # Multi-mention clusters must not be merged together.
    assert _same_cluster(state, 0, 1)
    assert _same_cluster(state, 2, 3)
    assert not _same_cluster(state, 0, 2)


def test_singleton_can_join_existing_multi_mention_cluster() -> None:
    words = ["Apple", "Apple", "giant"]
    doc = _make_document(words)
    mentions = [
        _mention(0, 0, 1, "Apple", head=_token(doc, 0), is_proper=True),
        _mention(1, 1, 2, "Apple", head=_token(doc, 1), is_proper=True),
        _mention(2, 2, 3, "giant", head=_token(doc, 2)),
    ]
    state = CorefState(mentions)
    assert state.merge(0, 1)

    fake_model = _FakeFastCorefModel(clusters=[[(0, 1), (2, 3)]])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    fastcoref_neural_pass(state, doc, backend)

    assert _same_cluster(state, 0, 2)


@pytest.mark.parametrize(
    ("first_kwargs", "second_kwargs"),
    [
        # Gender clash
        ({"genders": frozenset({"Masc"})}, {"genders": frozenset({"Fem"})}),
        # Number clash
        ({"numbers": frozenset({"Sing"})}, {"numbers": frozenset({"Plur"})}),
        # Animacy clash
        ({"animacies": frozenset({"animate"})}, {"animacies": frozenset({"inanimate"})}),
    ],
)
def test_can_merge_blocks_attribute_clashes(
    first_kwargs: dict[str, Any], second_kwargs: dict[str, Any]
) -> None:
    words = ["first", "second"]
    doc = _make_document(words)
    mentions = [
        _mention(0, 0, 1, "first", head=_token(doc, 0), **first_kwargs),
        _mention(1, 1, 2, "second", head=_token(doc, 1), **second_kwargs),
    ]
    state = CorefState(mentions)
    fake_model = _FakeFastCorefModel(clusters=[[(0, 1), (1, 2)]])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    fastcoref_neural_pass(state, doc, backend)

    assert not _same_cluster(state, 0, 1)


def test_can_merge_blocks_incompatible_persons() -> None:
    words = ["John", "Smith", "Mary", "Jones"]
    doc = _make_document(words)
    mentions = [
        _mention(
            0,
            0,
            2,
            "John Smith",
            head=_token(doc, 1),
            is_proper=True,
            is_entity=True,
            ner_types=frozenset({"PERSON"}),
        ),
        _mention(
            1,
            2,
            4,
            "Mary Jones",
            head=_token(doc, 3),
            is_proper=True,
            is_entity=True,
            ner_types=frozenset({"PERSON"}),
        ),
    ]
    state = CorefState(mentions)
    fake_model = _FakeFastCorefModel(clusters=[[(0, 2), (2, 4)]])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    fastcoref_neural_pass(state, doc, backend)

    assert not _same_cluster(state, 0, 1)


def test_can_merge_blocks_i_within_i_nested_spans() -> None:
    words = ["the", "president", "of", "France"]
    doc = _make_document(words)
    mentions = [
        _mention(0, 0, 4, "the president of France", head=_token(doc, 1), sentence_index=0),
        _mention(1, 3, 4, "France", head=_token(doc, 3), sentence_index=0, is_proper=True),
    ]
    state = CorefState(mentions)
    fake_model = _FakeFastCorefModel(clusters=[[(0, 4), (3, 4)]])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    fastcoref_neural_pass(state, doc, backend)

    assert not _same_cluster(state, 0, 1)


# --------------------------------------------------------------------------------------------------------------------
# AC4: HybridCorefPipeline pluggable backend integration
# --------------------------------------------------------------------------------------------------------------------


def test_hybrid_pipeline_runs_fastcoref_backend_in_neural_stage(monkeypatch: pytest.MonkeyPatch) -> None:
    words = ["Apple", "announced", "earnings", ".", "The", "giant", "grew", "."]
    doc = _make_document(words)
    fake_model = _FakeFastCorefModel(clusters=[[(0, 1), (4, 6)]])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    mentions = [
        _mention(0, 0, 1, "Apple", head=_token(doc, 0), is_proper=True),
        _mention(1, 4, 6, "The giant", head=_token(doc, 5)),
    ]
    monkeypatch.setattr("lang3s.nlp.pipeline.coref.hybrid.extract_sieve_mentions", lambda _doc: mentions)

    pipeline = HybridCorefPipeline(neural_backend=backend, stages=("neural",))

    assert pipeline.stages == ("neural",)
    pipeline.run(doc)

    assert len(fake_model.predict_calls) == 1
    assert doc.text is not None
    assert len(doc.text.entities) == 2


def test_hybrid_pipeline_drops_neural_when_stage_excluded() -> None:
    fake_model = _FakeFastCorefModel(clusters=[])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    pipeline = HybridCorefPipeline(neural_backend=backend, stages=("sieve", "hobbs"))

    assert pipeline.stages == ("sieve", "hobbs")


def test_hybrid_pipeline_rejects_both_ranker_and_neural_backend() -> None:
    fake_model = _FakeFastCorefModel(clusters=[])
    backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)

    with pytest.raises(ValueError, match="ranker"):
        HybridCorefPipeline(ranker=object(), neural_backend=backend)  # type: ignore[arg-type]


def test_hybrid_pipeline_load_with_fastcoref_model_uses_backend_loader(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_model = _FakeFastCorefModel(clusters=[])
    expected_backend = FastCorefBackend(model=fake_model, model_name=LINGMESS_MODEL)
    calls: list[tuple[str, str]] = []

    def fake_load(cls: type[FastCorefBackend], model_name: str = FCOREF_MODEL, device: str = "cpu") -> FastCorefBackend:
        calls.append((model_name, device))
        return expected_backend

    monkeypatch.setattr(FastCorefBackend, "load", classmethod(fake_load))

    pipeline = HybridCorefPipeline.load(device="cpu", fastcoref_model=LINGMESS_MODEL)

    assert calls == [(LINGMESS_MODEL, "cpu")]
    assert pipeline.neural_backend is expected_backend
    assert "neural" in pipeline.stages


def test_hybrid_pipeline_load_defaults_to_fcoref_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_model = _FakeFastCorefModel(clusters=[])
    expected_backend = FastCorefBackend(model=fake_model, model_name=FCOREF_MODEL)
    calls: list[tuple[str, str]] = []
    ranker_calls: list[object] = []

    def fake_load(cls: type[FastCorefBackend], model_name: str = FCOREF_MODEL, device: str = "cpu") -> FastCorefBackend:
        calls.append((model_name, device))
        return expected_backend

    monkeypatch.setattr(FastCorefBackend, "load", classmethod(fake_load))
    monkeypatch.setattr(
        "lang3s.nlp.pipeline.coref.hybrid.load_ranker",
        lambda *args, **kwargs: ranker_calls.append((args, kwargs)),
    )

    pipeline = HybridCorefPipeline.load(device="cpu")

    assert calls == [(FCOREF_MODEL, "cpu")]
    assert ranker_calls == []
    assert pipeline.neural_backend is expected_backend
    assert pipeline.ranker is None
    assert pipeline.stages == ("sieve", "neural", "hobbs")


def test_hybrid_pipeline_load_with_explicit_path_loads_ranker_instead_of_fcoref(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    backend_calls: list[tuple[str, str]] = []
    ranker_calls: list[tuple[Path, str]] = []
    fake_ranker = types.SimpleNamespace(merge_threshold=0.5)
    checkpoint = tmp_path / "custom-coref.pt"

    def fake_backend_load(
        cls: type[FastCorefBackend], model_name: str = FCOREF_MODEL, device: str = "cpu"
    ) -> FastCorefBackend:
        backend_calls.append((model_name, device))
        return FastCorefBackend(model=_FakeFastCorefModel(clusters=[]), model_name=model_name)

    def fake_load_ranker(filepath: Path, device: str) -> Any:
        ranker_calls.append((filepath, device))
        return fake_ranker

    monkeypatch.setattr(FastCorefBackend, "load", classmethod(fake_backend_load))
    monkeypatch.setattr("lang3s.nlp.pipeline.coref.hybrid.load_ranker", fake_load_ranker)

    pipeline = HybridCorefPipeline.load(device="cuda:0", path=checkpoint)

    assert backend_calls == []
    assert ranker_calls == [(checkpoint, "cuda:0")]
    assert pipeline.ranker is fake_ranker
    assert pipeline.neural_backend is None
    assert pipeline.stages == ("sieve", "neural", "hobbs")


def test_hybrid_pipeline_load_skips_neural_load_when_neural_stage_omitted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend_calls: list[tuple[str, str]] = []
    ranker_calls: list[object] = []

    def fake_backend_load(
        cls: type[FastCorefBackend], model_name: str = FCOREF_MODEL, device: str = "cpu"
    ) -> FastCorefBackend:
        backend_calls.append((model_name, device))
        return FastCorefBackend(model=_FakeFastCorefModel(clusters=[]), model_name=model_name)

    monkeypatch.setattr(FastCorefBackend, "load", classmethod(fake_backend_load))
    monkeypatch.setattr(
        "lang3s.nlp.pipeline.coref.hybrid.load_ranker",
        lambda *args, **kwargs: ranker_calls.append((args, kwargs)),
    )

    pipeline = HybridCorefPipeline.load(stages=("sieve", "hobbs"))

    assert backend_calls == []
    assert ranker_calls == []
    assert pipeline.neural_backend is None
    assert pipeline.ranker is None
    assert pipeline.stages == ("sieve", "hobbs")


def test_hybrid_pipeline_load_with_fastcoref_model_and_no_neural_stage_skips_loading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend_calls: list[tuple[str, str]] = []

    def fake_backend_load(
        cls: type[FastCorefBackend], model_name: str = FCOREF_MODEL, device: str = "cpu"
    ) -> FastCorefBackend:
        backend_calls.append((model_name, device))
        return FastCorefBackend(model=_FakeFastCorefModel(clusters=[]), model_name=model_name)

    monkeypatch.setattr(FastCorefBackend, "load", classmethod(fake_backend_load))

    pipeline = HybridCorefPipeline.load(stages=("sieve",), fastcoref_model=LINGMESS_MODEL)

    assert backend_calls == []
    assert pipeline.neural_backend is None
    assert pipeline.stages == ("sieve",)


def test_transformers_v5_shim_patches_fcoref_and_lingmess(monkeypatch: pytest.MonkeyPatch) -> None:
    from lang3s.nlp.pipeline.coref.sieve_fastcoref import (  # pyright: ignore[reportPrivateUsage]
        _patch_fastcoref_for_transformers_v5,
    )

    class FakeFCorefModel:
        pass

    init_seen: list[str | None] = []

    class FakeLingMessModel:
        def __init__(self, config: Any) -> None:
            init_seen.append(getattr(config, "_attn_implementation", None))

    fcoref_mod = types.ModuleType("fastcoref.coref_models.modeling_fcoref")
    fcoref_mod.FCorefModel = FakeFCorefModel  # type: ignore[attr-defined]
    lingmess_mod = types.ModuleType("fastcoref.coref_models.modeling_lingmess")
    lingmess_mod.LingMessModel = FakeLingMessModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fastcoref.coref_models.modeling_fcoref", fcoref_mod)
    monkeypatch.setitem(sys.modules, "fastcoref.coref_models.modeling_lingmess", lingmess_mod)

    _patch_fastcoref_for_transformers_v5("FCoref")
    _patch_fastcoref_for_transformers_v5("LingMessCoref")
    # Calling twice must be idempotent.
    _patch_fastcoref_for_transformers_v5("LingMessCoref")

    assert FakeFCorefModel.all_tied_weights_keys == {}  # type: ignore[attr-defined]
    assert FakeLingMessModel.all_tied_weights_keys == {}  # type: ignore[attr-defined]

    unset_cfg = types.SimpleNamespace(_attn_implementation=None)
    FakeLingMessModel(unset_cfg)
    explicit_cfg = types.SimpleNamespace(_attn_implementation="sdpa")
    FakeLingMessModel(explicit_cfg)

    assert init_seen == ["eager", "sdpa"]
