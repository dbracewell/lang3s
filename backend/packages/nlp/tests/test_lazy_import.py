"""Fresh-subprocess lazy-import checks and lazy package surface behavior for `lang3s.nlp`."""

import inspect
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

_LEAK_SCRIPT = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
watched = json.loads(sys.argv[2])
print("@@RESULT@@" + json.dumps([m for m in watched if m in sys.modules]))
"""

_NLP_SURFACE_SCRIPT = """
import json, sys
import lang3s.nlp
heavy = json.loads(sys.argv[1])
print("@@RESULT@@" + json.dumps({
    "all": list(lang3s.nlp.__all__),
    "in_dir": "download_models" in dir(lang3s.nlp),
    "leaked": [m for m in heavy if m in sys.modules],
}))
"""

_NLP_IDENTITY_SCRIPT = """
import json
from lang3s.nlp import download_models
import lang3s.nlp
import lang3s.nlp.download
print("@@RESULT@@" + json.dumps({
    "same": download_models is lang3s.nlp.download.download_models,
    "attr_same": lang3s.nlp.download_models is lang3s.nlp.download.download_models,
}))
"""

_TOPIC_SURFACE_SCRIPT = """
import json, sys
from lang3s.nlp.pipeline.topic import REDUCER_FILE_NAME
import lang3s.nlp.pipeline.topic as topic
heavy = json.loads(sys.argv[1])
names = dir(topic)
print("@@RESULT@@" + json.dumps({
    "value": REDUCER_FILE_NAME,
    "all": list(topic.__all__),
    "in_dir": [n for n in ("REDUCER_FILE_NAME", "Lang3sTopicModel") if n in names],
    "leaked": [m for m in heavy if m in sys.modules],
}))
"""

_TOPIC_IDENTITY_SCRIPT = """
import json
from lang3s.nlp.pipeline.topic import Lang3sTopicModel, REDUCER_FILE_NAME
import lang3s.nlp.pipeline.topic as topic
import lang3s.nlp.pipeline.topic.model as model
print("@@RESULT@@" + json.dumps({
    "same_class": Lang3sTopicModel is model.Lang3sTopicModel,
    "attr_same_class": topic.Lang3sTopicModel is model.Lang3sTopicModel,
    "is_class": isinstance(Lang3sTopicModel, type),
    "model_constant": model.REDUCER_FILE_NAME,
    "package_constant": REDUCER_FILE_NAME,
}))
"""

_UNKNOWN_ATTR_SCRIPT = """
import importlib, json, sys
mod = importlib.import_module(sys.argv[1])
try:
    getattr(mod, "definitely_not_a_real_attribute")
    result = None
except AttributeError as exc:
    result = {"type": "AttributeError", "message": str(exc)}
except BaseException as exc:
    result = {"type": type(exc).__name__, "message": str(exc)}
print("@@RESULT@@" + json.dumps(result))
"""


def _isolated_env(tmp_path: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    env.pop("LANG3S_ENV_FILE", None)
    return env


def _workdir(tmp_path: Path) -> Path:
    workdir = tmp_path / "cwd"
    workdir.mkdir(exist_ok=True)
    return workdir


def _run_script(script: str, *args: str, tmp_path: Path) -> object:
    proc = subprocess.run(
        [sys.executable, "-c", script, *args],
        capture_output=True,
        text=True,
        env=_isolated_env(tmp_path),
        cwd=_workdir(tmp_path),
        timeout=120,
    )
    assert proc.returncode == 0, f"subprocess exited {proc.returncode}:\n{proc.stderr[-4000:]}"
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@RESULT@@")]
    assert marker, f"subprocess printed no result:\n{proc.stderr[-4000:]}"
    return json.loads(marker[-1].removeprefix("@@RESULT@@"))


@pytest.mark.parametrize(
    ("module", "forbidden"),
    [
        ("lang3s.nlp", ["gliner", "spacy", "transformers", "torch"]),
        ("lang3s.nlp.ontology", ["gliner", "spacy", "transformers", "torch"]),
        ("lang3s.nlp.pipeline.typedefs", ["gliner", "sklearn"]),
        ("lang3s.nlp.pipeline.coref", ["torch", "lang3s.nlp.pipeline.spacy", "gliner"]),
        ("lang3s.nlp.pipeline.coref.gender_lexicon", ["gliner", "sklearn", "nltk"]),
        ("lang3s.nlp.pipeline.topic", ["numpy", "sklearn", "hnswlib", "pydantic_ai", "torch", "spacy"]),
    ],
)
def test_lightweight_nlp_module_loads_no_heavy_libraries(tmp_path: Path, module: str, forbidden: list[str]):
    leaked = _run_script(_LEAK_SCRIPT, module, json.dumps(forbidden), tmp_path=tmp_path)
    assert leaked == [], f"importing {module} loaded: {leaked}"


def test_nlp_lazy_download_models_surface_and_identity(tmp_path: Path):
    surface = _run_script(
        _NLP_SURFACE_SCRIPT, json.dumps(["gliner", "spacy", "transformers", "torch"]), tmp_path=tmp_path
    )
    assert isinstance(surface, dict)
    assert "download_models" in surface["all"]
    assert surface["in_dir"] is True
    assert surface["leaked"] == []

    identity = _run_script(_NLP_IDENTITY_SCRIPT, tmp_path=tmp_path)
    assert identity == {"same": True, "attr_same": True}


def test_topic_package_lazy_surface_and_identity(tmp_path: Path):
    surface = _run_script(
        _TOPIC_SURFACE_SCRIPT,
        json.dumps(["numpy", "sklearn", "hnswlib", "pydantic_ai", "torch", "spacy"]),
        tmp_path=tmp_path,
    )
    assert isinstance(surface, dict)
    assert surface["value"] == "topic_reducer.npz"
    assert sorted(surface["all"]) == ["Lang3sTopicModel", "REDUCER_FILE_NAME"]
    assert sorted(surface["in_dir"]) == ["Lang3sTopicModel", "REDUCER_FILE_NAME"]
    assert surface["leaked"] == []

    identity = _run_script(_TOPIC_IDENTITY_SCRIPT, tmp_path=tmp_path)
    assert identity == {
        "same_class": True,
        "attr_same_class": True,
        "is_class": True,
        "model_constant": "topic_reducer.npz",
        "package_constant": "topic_reducer.npz",
    }


@pytest.mark.parametrize("module", ["lang3s.nlp", "lang3s.nlp.pipeline.topic"])
def test_lazy_package_unknown_attribute_raises_attribute_error(tmp_path: Path, module: str):
    result = _run_script(_UNKNOWN_ATTR_SCRIPT, module, tmp_path=tmp_path)
    assert isinstance(result, dict)
    assert result["type"] == "AttributeError"
    assert "definitely_not_a_real_attribute" in result["message"]


def test_download_cli_help_exits_zero(tmp_path: Path):
    proc = subprocess.run(
        [sys.executable, "-m", "lang3s.nlp", "download", "--help"],
        capture_output=True,
        text=True,
        env=_isolated_env(tmp_path),
        cwd=_workdir(tmp_path),
        timeout=120,
    )
    assert proc.returncode == 0, f"exit {proc.returncode}:\n{proc.stderr[-4000:]}"
    assert "Usage" in proc.stdout


def test_main_builds_default_pipeline_with_expected_steps(monkeypatch: pytest.MonkeyPatch):
    import lang3s.nlp.main as nlp_main
    from lang3s.nlp.pipeline.core import build_pipeline
    from lang3s.nlp.pipeline.coref.pipeline_step import coref_pipeline_step
    from lang3s.nlp.pipeline.event import event_extraction_step
    from lang3s.nlp.pipeline.heavy_tagger import heavy_tagger_step
    from lang3s.nlp.pipeline.keyword import keyphrase_extraction_step
    from lang3s.nlp.pipeline.ner import ner_pipeline_step

    calls: list[dict[str, Any]] = []
    sentinel = object()
    signature = inspect.signature(build_pipeline)

    def recorder(*args: Any, **kwargs: Any) -> object:
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        calls.append(dict(bound.arguments))
        return sentinel

    monkeypatch.setattr(nlp_main, "build_pipeline", recorder)
    monkeypatch.setattr(nlp_main, "_default_pipeline", None)

    assert nlp_main._get_default_pipeline() is sentinel  # pyright: ignore[reportPrivateUsage]
    assert len(calls) == 1
    call = calls[0]
    assert call["default_language"] == "en"
    steps = list(call["steps"])
    expected = [
        heavy_tagger_step,
        ner_pipeline_step,
        coref_pipeline_step,
        event_extraction_step,
        keyphrase_extraction_step,
    ]
    assert len(steps) == len(expected)
    assert all(got is want for got, want in zip(steps, expected, strict=True)), steps
    assert call["task_runner"] is None
    assert call["warmup"] is False
