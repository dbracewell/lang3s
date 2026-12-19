"""Story 049: importing one ``lang3s.nlp.pipeline`` module loads only the libraries that module uses.

The leak checks run in a fresh subprocess (``ROOT_DIR`` pointing at a missing directory, a working directory without
``.env``) so modules already imported by pytest or other tests can't hide a leak. The barrel and call-site checks
parse source with ``ast``; the ``lang3s.nlp.main`` pipeline check replaces ``build_pipeline`` with a recorder, so no
model is loaded or downloaded.
"""

import ast
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

NLP_SRC = Path(__file__).resolve().parents[1] / "src" / "lang3s" / "nlp"
PIPELINE_INIT = NLP_SRC / "pipeline" / "__init__.py"
MAIN_PY = NLP_SRC / "main.py"
FORMER_PIPELINE_EXPORTS = [
    "build_pipeline",
    "Pipeline",
    "PipelineStep",
    "ner_pipeline_step",
    "coref_pipeline_step",
    "heavy_tagger_step",
    "event_extraction_step",
    "keyphrase_extraction_step",
]

# Imports the module named in argv[1], then prints a JSON list of the modules in argv[2] that ended up in sys.modules.
_LEAK_SCRIPT = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
watched = json.loads(sys.argv[2])
print("@@RESULT@@" + json.dumps([m for m in watched if m in sys.modules]))
"""


def _leaked_modules(module: str, watched: list[str], tmp_path: Path) -> list[str]:
    env = dict(os.environ)
    # A relative LANG3S_ENV_FILE (e.g. `../.env` from `pnpm uv`) does not resolve from the temp cwd below.
    env.pop("LANG3S_ENV_FILE", None)
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    workdir = tmp_path / "cwd"
    workdir.mkdir()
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
        f"import of {module} failed (exit {proc.returncode}, marker found: {bool(marker)}):\n"
        f"--- stdout ---\n{proc.stdout[-2000:]}\n--- stderr ---\n{proc.stderr[-4000:]}"
    )
    return json.loads(marker[-1].removeprefix("@@RESULT@@"))


# --- AC1: typedefs loads neither GLiNER nor scikit-learn ------------------------------------------------------------


def test_typedefs_import_does_not_load_gliner_or_sklearn(tmp_path: Path):
    leaked = _leaked_modules("lang3s.nlp.pipeline.typedefs", ["gliner", "sklearn"], tmp_path)
    assert leaked == [], f"importing lang3s.nlp.pipeline.typedefs loaded: {leaked}"


# --- AC2: coref does not load GLiNER --------------------------------------------------------------------------------


def test_coref_import_does_not_load_gliner(tmp_path: Path):
    leaked = _leaked_modules("lang3s.nlp.pipeline.coref", ["gliner"], tmp_path)
    assert leaked == [], f"importing lang3s.nlp.pipeline.coref loaded: {leaked}"


# --- AC3: the pipeline package re-exports nothing --------------------------------------------------------------------


def _is_docstring(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)


def test_pipeline_init_has_no_imports_or_all():
    tree = ast.parse(PIPELINE_INIT.read_text(encoding="utf-8"), filename=str(PIPELINE_INIT))
    imports = [f"line {n.lineno}" for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert imports == [], f"lang3s/nlp/pipeline/__init__.py still imports at {imports}"
    other = [f"line {s.lineno}: {type(s).__name__}" for s in tree.body if not _is_docstring(s)]
    assert other == [], f"lang3s/nlp/pipeline/__init__.py should hold at most a docstring, found {other}"


def test_pipeline_init_defines_no_all_at_runtime():
    import lang3s.nlp.pipeline as pipeline_pkg

    assert not hasattr(pipeline_pkg, "__all__")
    # Submodules (e.g. ``heavy_tagger``) become attributes once imported; only the former re-exports are checked.
    # ``hasattr`` (not ``vars``) also catches lazy re-exports through a module-level ``__getattr__``.
    exposed = [name for name in FORMER_PIPELINE_EXPORTS if hasattr(pipeline_pkg, name)]
    assert exposed == [], f"lang3s.nlp.pipeline still exposes {exposed}"


# --- AC3: lang3s.nlp.main imports steps from their own modules and builds the same pipeline ------------------------


def _imports_from_pipeline_package(path: Path) -> list[str]:
    """Return ``file:line`` for every ``from lang3s.nlp.pipeline import ...`` (the package itself)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return [
        f"{path.name}:{node.lineno}"
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "lang3s.nlp.pipeline"
    ]


def test_main_does_not_import_from_pipeline_package():
    hits = _imports_from_pipeline_package(MAIN_PY)
    assert hits == [], f"lang3s.nlp.main imports from the lang3s.nlp.pipeline package: {hits}"


def test_main_builds_default_pipeline_with_same_steps(monkeypatch: pytest.MonkeyPatch):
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


# --- Story 109 AC6: the gender lexicon loads no heavy dependency ----------------------------------------------------

GENDER_LEXICON_PY = NLP_SRC / "pipeline" / "coref" / "gender_lexicon.py"
_HEAVY_ROOTS = {"torch", "gliner", "transformers", "sklearn", "nltk", "spacy", "numpy", "pydantic_ai"}


def test_gender_lexicon_import_does_not_load_gliner_sklearn_or_nltk(tmp_path: Path):
    # The coref package itself already loads torch/spaCy/numpy; the lexicon must not add anything on top of that.
    leaked = _leaked_modules("lang3s.nlp.pipeline.coref.gender_lexicon", ["gliner", "sklearn", "nltk"], tmp_path)
    assert leaked == [], f"importing lang3s.nlp.pipeline.coref.gender_lexicon loaded: {leaked}"


def test_gender_lexicon_module_imports_no_heavy_library():
    tree = ast.parse(GENDER_LEXICON_PY.read_text(encoding="utf-8"), filename=str(GENDER_LEXICON_PY))
    roots: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.append(node.module.split(".")[0])
    heavy = sorted(set(roots) & _HEAVY_ROOTS)
    assert heavy == [], f"gender_lexicon.py imports heavy libraries: {heavy}"
