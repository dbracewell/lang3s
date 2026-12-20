"""Story 138: the coref package follows the heavy-package convention and keeps its evaluation tooling in ``eval/``.

- AC1: in a fresh interpreter, ``import lang3s.nlp.pipeline.coref`` loads neither ``torch`` nor
  ``lang3s.nlp.pipeline.spacy``. Positive controls show the same check does see them
  (``ranker`` loads ``torch``; ``eval.benchmark`` loads the spaCy pipeline).
- AC2: no module in the coref package starts with an underscore except ``__init__.py``; every runtime module sits
  directly in the package folder, and the three evaluation modules live in ``eval/``.
- AC3: ``coref/__init__.py`` and ``coref/eval/__init__.py`` hold at most a docstring (no imports, no ``__all__``).
  ``lang3s.nlp.main``, ``lang3s.services.apps.annotation``, ``lang3s.nlp.coref_benchmark`` and
  ``lang3s.training.coref`` import names from the public modules, never from the package root, and no source file
  imports a ``lang3s.nlp.pipeline.coref._<module>`` path.
- AC4: ``lang3s.nlp.pipeline.coref.eval.benchmark`` / ``.conll_metrics`` / ``.coref_eval`` import and define the
  evaluation names; the ``coref-eval`` command keeps exactly its options.

The import checks run in a subprocess (``ROOT_DIR`` pointing at a missing directory, a working directory without
``.env``) so modules already imported by pytest can't hide a leak. The source checks parse files with ``ast``.
"""

import ast
import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

PACKAGES_DIR = Path(__file__).resolve().parents[2]
NLP_SRC = PACKAGES_DIR / "nlp" / "src" / "lang3s" / "nlp"
COREF_DIR = NLP_SRC / "pipeline" / "coref"
EVAL_DIR = COREF_DIR / "eval"
COREF_PACKAGE = "lang3s.nlp.pipeline.coref"

RUNTIME_MODULES = [
    "cluster_naming",
    "direct_speech",
    "gender_lexicon",
    "gender_words",
    "helper",
    "hobbs",
    "hybrid",
    "mention_gender",
    "neural_examples",
    "nominal_classes",
    "person_names",
    "pipeline_step",
    "quotes",
    "ranker",
    "sieve_fastcoref",
    "sieve_head_match",
    "sieve_mentions",
    "sieve_neural",
    "sieve_passes",
    "sieve_precise",
    "sieve_pronouns",
    "sieve_state",
]
EVAL_MODULES = ["benchmark", "conll_metrics", "coref_eval"]
DATA_FILES = ["gender_data.json.gz", "group_nouns.txt", "nominal_classes.txt", "person_nouns.txt", "NOTICE"]

MAIN_PY = NLP_SRC / "main.py"
COREF_BENCHMARK_PY = NLP_SRC / "coref_benchmark.py"
ANNOTATION_PY = PACKAGES_DIR / "services" / "src" / "lang3s" / "services" / "apps" / "annotation.py"
TRAINING_COREF_DIR = PACKAGES_DIR / "training" / "src" / "lang3s" / "training" / "coref"


# ====================================================================================================================
# AC1: importing the coref package loads neither torch nor the spaCy pipeline module
# ====================================================================================================================

# Imports the module named in argv[1], then prints a JSON list of the modules in argv[2] that ended up in sys.modules.
_LEAK_SCRIPT = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
watched = json.loads(sys.argv[2])
print("@@RESULT@@" + json.dumps([m for m in watched if m in sys.modules]))
"""

WATCHED = ["torch", "lang3s.nlp.pipeline.spacy"]


def _loaded_modules(module: str, watched: list[str], tmp_path: Path) -> list[str]:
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


def test_ac1_importing_the_coref_package_loads_neither_torch_nor_the_spacy_pipeline(tmp_path: Path):
    loaded = _loaded_modules(COREF_PACKAGE, WATCHED, tmp_path)

    assert loaded == [], f"importing {COREF_PACKAGE} loaded: {loaded}"


def test_ac1_positive_control_the_check_sees_torch(tmp_path: Path):
    # Guards the check above against passing vacuously for torch: the ranker module does load it.
    loaded = _loaded_modules(f"{COREF_PACKAGE}.ranker", WATCHED, tmp_path)

    assert "torch" in loaded


def test_ac1_positive_control_the_check_sees_the_spacy_pipeline(tmp_path: Path):
    # Guards the check above against passing vacuously for the spaCy pipeline: no runtime coref module loads it, but
    # the evaluation benchmark does (it builds the core pipeline).
    loaded = _loaded_modules(f"{COREF_PACKAGE}.eval.benchmark", WATCHED, tmp_path)

    assert "lang3s.nlp.pipeline.spacy" in loaded


# ====================================================================================================================
# AC2: public module names, runtime modules at the top level, evaluation modules in eval/
# ====================================================================================================================


def _python_files(directory: Path) -> list[Path]:
    return sorted(p for p in directory.rglob("*.py") if "__pycache__" not in p.parts)


def test_ac2_the_scan_sees_the_coref_package():
    # Guards the scan below against silently scanning nothing.
    files = _python_files(COREF_DIR)

    assert COREF_DIR / "__init__.py" in files
    assert COREF_DIR / "ranker.py" in files


def test_ac2_no_coref_module_starts_with_an_underscore_except_init():
    offenders = [
        str(p.relative_to(COREF_DIR))
        for p in _python_files(COREF_DIR)
        if p.name.startswith("_") and p.name != "__init__.py"
    ]

    assert offenders == [], f"underscore modules remain in the coref package: {offenders}"


@pytest.mark.parametrize("name", RUNTIME_MODULES)
def test_ac2_runtime_module_sits_directly_in_the_package_folder(name: str):
    assert (COREF_DIR / f"{name}.py").is_file(), f"{name}.py is missing from {COREF_DIR}"


def test_ac2_eval_is_a_subpackage_with_an_init():
    assert EVAL_DIR.is_dir(), f"{EVAL_DIR} does not exist"
    assert (EVAL_DIR / "__init__.py").is_file()


@pytest.mark.parametrize("name", EVAL_MODULES)
def test_ac2_eval_module_lives_in_the_eval_subpackage(name: str):
    assert (EVAL_DIR / f"{name}.py").is_file(), f"eval/{name}.py is missing"


@pytest.mark.parametrize("name", EVAL_MODULES)
def test_ac2_eval_module_is_not_at_the_package_top_level(name: str):
    assert not (COREF_DIR / f"{name}.py").exists()
    assert not (COREF_DIR / f"_{name}.py").exists()


def test_ac2_eval_holds_only_the_evaluation_modules():
    names = sorted(p.stem for p in EVAL_DIR.glob("*.py"))

    assert names == sorted(["__init__", *EVAL_MODULES])


def test_ac2_top_level_modules_are_exactly_the_runtime_modules():
    names = sorted(p.stem for p in COREF_DIR.glob("*.py"))

    assert names == sorted(["__init__", *RUNTIME_MODULES])


@pytest.mark.parametrize("name", DATA_FILES)
def test_ac2_data_files_stay_in_the_package_folder(name: str):
    assert (COREF_DIR / name).is_file()


# ====================================================================================================================
# AC3: the package roots hold at most a docstring
# ====================================================================================================================


def _is_docstring(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


@pytest.mark.parametrize("init", [COREF_DIR / "__init__.py", EVAL_DIR / "__init__.py"], ids=["coref", "eval"])
def test_ac3_package_init_has_no_imports(init: Path):
    assert init.is_file(), f"{init.relative_to(PACKAGES_DIR)} does not exist"
    imports = [f"line {n.lineno}" for n in ast.walk(_parse(init)) if isinstance(n, (ast.Import, ast.ImportFrom))]

    assert imports == [], f"{init.relative_to(PACKAGES_DIR)} still imports at {imports}"


@pytest.mark.parametrize("init", [COREF_DIR / "__init__.py", EVAL_DIR / "__init__.py"], ids=["coref", "eval"])
def test_ac3_package_init_holds_at_most_a_docstring(init: Path):
    assert init.is_file(), f"{init.relative_to(PACKAGES_DIR)} does not exist"
    other = [f"line {s.lineno}: {type(s).__name__}" for s in _parse(init).body if not _is_docstring(s)]

    assert other == [], f"{init.relative_to(PACKAGES_DIR)} should hold at most a docstring, found {other}"


@pytest.mark.parametrize("module", [COREF_PACKAGE, f"{COREF_PACKAGE}.eval"])
def test_ac3_package_defines_no_all_at_runtime(module: str):
    package = importlib.import_module(module)

    assert not hasattr(package, "__all__")


def test_ac3_coref_package_exposes_no_former_reexport():
    package = importlib.import_module(COREF_PACKAGE)
    former = ["HybridCorefPipeline", "FastCorefRanker", "coref_pipeline_step", "run_profiles", "muc", "CorefState"]

    # Submodules become attributes once imported; only the former re-exported names are checked.
    exposed = [name for name in former if hasattr(package, name)]
    assert exposed == [], f"{COREF_PACKAGE} still exposes {exposed}"


# ====================================================================================================================
# AC3: callers import names from the public modules, never from the package root
# ====================================================================================================================


def _is_coref_submodule(name: str) -> bool:
    """``from lang3s.nlp.pipeline.coref import <name>`` is a module import when ``<name>`` is a public submodule."""
    if name.startswith("_"):
        return False
    return (COREF_DIR / f"{name}.py").is_file() or (COREF_DIR / name / "__init__.py").is_file()


def _package_root_name_imports(path: Path) -> list[str]:
    """``file:line name`` for every name imported from the ``lang3s.nlp.pipeline.coref`` package root.

    ``import lang3s.nlp.pipeline.coref as pkg`` (the package object itself, e.g. for its folder path) and
    ``from lang3s.nlp.pipeline.coref import <public submodule>`` are not name imports and are allowed.
    """
    hits: list[str] = []
    for node in ast.walk(_parse(path)):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == COREF_PACKAGE:
            hits.extend(f"{path.name}:{node.lineno} {a.name}" for a in node.names if not _is_coref_submodule(a.name))
    return hits


def _coref_module_imports(path: Path) -> list[str]:
    """Every ``lang3s.nlp.pipeline.coref.<module>`` path the file imports from."""
    modules: list[str] = []
    for node in ast.walk(_parse(path)):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module.startswith(f"{COREF_PACKAGE}."):
                modules.append(node.module)
        elif isinstance(node, ast.Import):
            modules.extend(a.name for a in node.names if a.name.startswith(f"{COREF_PACKAGE}."))
    return modules


def _training_coref_files() -> list[Path]:
    return _python_files(TRAINING_COREF_DIR)


CALLERS = [MAIN_PY, ANNOTATION_PY, COREF_BENCHMARK_PY]


def test_ac3_the_caller_scan_sees_the_callers():
    for path in CALLERS:
        assert path.is_file(), path
    assert TRAINING_COREF_DIR / "train_coref_ranker.py" in _training_coref_files()
    assert TRAINING_COREF_DIR / "feature_cache.py" in _training_coref_files()


@pytest.mark.parametrize("path", CALLERS, ids=lambda p: p.name)
def test_ac3_caller_does_not_import_names_from_the_coref_package_root(path: Path):
    hits = _package_root_name_imports(path)

    assert hits == [], f"{path.name} imports names from the {COREF_PACKAGE} package root: {hits}"


@pytest.mark.parametrize("path", CALLERS, ids=lambda p: p.name)
def test_ac3_caller_imports_from_a_public_coref_module(path: Path):
    modules = _coref_module_imports(path)

    assert modules, f"{path.name} imports no lang3s.nlp.pipeline.coref.<module>"
    private = [m for m in modules if any(part.startswith("_") for part in m.split("."))]
    assert private == [], f"{path.name} imports private coref modules: {private}"


def test_ac3_training_coref_does_not_import_names_from_the_coref_package_root():
    hits = [hit for path in _training_coref_files() for hit in _package_root_name_imports(path)]

    assert hits == [], f"lang3s.training.coref imports names from the {COREF_PACKAGE} package root: {hits}"


def test_ac3_training_coref_imports_from_public_coref_modules():
    modules = [m for path in _training_coref_files() for m in _coref_module_imports(path)]

    assert modules, "lang3s.training.coref imports no lang3s.nlp.pipeline.coref.<module>"
    private = [m for m in modules if any(part.startswith("_") for part in m.split("."))]
    assert private == [], f"lang3s.training.coref imports private coref modules: {private}"


def test_ac3_coref_benchmark_imports_the_evaluation_code_from_eval():
    modules = _coref_module_imports(COREF_BENCHMARK_PY)

    assert any(m.startswith(f"{COREF_PACKAGE}.eval.") for m in modules), modules


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("from lang3s.nlp.pipeline.coref import coref_pipeline_step\n", ["probe.py:1 coref_pipeline_step"]),
        ("from lang3s.nlp.pipeline.coref import ranker, HybridCorefPipeline\n", ["probe.py:1 HybridCorefPipeline"]),
        ("from lang3s.nlp.pipeline.coref import _hybrid\n", ["probe.py:1 _hybrid"]),
        ("from lang3s.nlp.pipeline.coref.ranker import FastCorefRanker\n", []),
        ("from lang3s.nlp.pipeline.coref import ranker\n", []),
        ("import lang3s.nlp.pipeline.coref as _coref_package\n", []),
    ],
)
def test_ac3_package_root_rule_flags_only_name_imports(tmp_path: Path, source: str, expected: list[str]):
    probe = tmp_path / "probe.py"
    probe.write_text(source, encoding="utf-8")

    assert _package_root_name_imports(probe) == expected


_PRIVATE_COREF_PATH = re.compile(re.escape(COREF_PACKAGE) + r"(?:\.eval)?\._[a-z]")


def _source_files() -> list[Path]:
    return sorted(p for src in PACKAGES_DIR.glob("*/src") for p in _python_files(src))


def test_ac3_the_source_scan_sees_every_package():
    files = set(_source_files())

    assert MAIN_PY in files
    assert ANNOTATION_PY in files
    assert TRAINING_COREF_DIR / "feature_cache.py" in files


def test_ac3_no_source_file_references_a_private_coref_module_path():
    offenders: list[str] = []
    for path in _source_files():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if _PRIVATE_COREF_PATH.search(line):
                offenders.append(f"{path.relative_to(PACKAGES_DIR)}:{lineno}: {line.strip()}")

    assert offenders == [], "private coref module paths are still referenced:\n" + "\n".join(offenders)


def test_ac3_no_coref_module_imports_a_private_sibling():
    offenders: list[str] = []
    for path in _python_files(COREF_DIR):
        for node in ast.walk(_parse(path)):
            if isinstance(node, ast.ImportFrom) and node.level > 0:
                parts = (node.module or "").split(".") + [a.name for a in node.names if node.module is None]
                if any(part.startswith("_") and not part.startswith("__") for part in parts):
                    offenders.append(f"{path.relative_to(COREF_DIR)}:{node.lineno}")

    assert offenders == [], f"relative imports of private coref modules: {offenders}"


# ====================================================================================================================
# AC4: the evaluation code lives in lang3s.nlp.pipeline.coref.eval
# ====================================================================================================================

EVAL_NAMES = {
    "benchmark": [
        "GENRES",
        "PROFILES",
        "TRAP_KINDS",
        "BenchmarkAlignmentError",
        "BenchmarkDocument",
        "ErrorCluster",
        "ProfileRun",
        "TrapViolation",
        "align_char_span",
        "false_merges",
        "false_splits",
        "load_benchmark",
        "load_conll",
        "load_dataset",
        "run_profiles",
        "trap_violations",
    ],
    "conll_metrics": [
        "CorefMetrics",
        "Score",
        "b_cubed",
        "ceaf_e",
        "evaluate_partitions",
        "kuhn_munkres",
        "micro_average",
        "muc",
    ],
    "coref_eval": [
        "PHENOMENA",
        "ComparisonReport",
        "CorpusEvaluation",
        "DocumentEvaluation",
        "GoldCluster",
        "GoldDocument",
        "compare_profiles",
        "evaluate_corpus",
        "evaluate_document",
        "extract_predicted_clusters",
        "mention_key",
    ],
}


def _eval_module(name: str) -> ModuleType:
    return importlib.import_module(f"{COREF_PACKAGE}.eval.{name}")


@pytest.mark.parametrize("name", EVAL_MODULES)
def test_ac4_eval_module_imports_from_the_eval_subpackage(name: str):
    module = _eval_module(name)

    assert module.__name__ == f"{COREF_PACKAGE}.eval.{name}"
    assert Path(str(module.__file__)).resolve() == (EVAL_DIR / f"{name}.py").resolve()


@pytest.mark.parametrize(("module", "name"), [(m, n) for m, names in EVAL_NAMES.items() for n in names])
def test_ac4_eval_module_defines_its_public_name(module: str, name: str):
    mod = _eval_module(module)

    assert hasattr(mod, name)
    assert name in mod.__all__


@pytest.mark.parametrize(
    ("module", "name"),
    # Functions and classes only; the upper-case constants are tuples without a ``__module__``.
    [(m, n) for m, names in EVAL_NAMES.items() for n in names if not n.isupper()],
)
def test_ac4_eval_function_or_class_is_defined_in_its_eval_module(module: str, name: str):
    obj = getattr(_eval_module(module), name)

    assert getattr(obj, "__module__", None) == f"{COREF_PACKAGE}.eval.{module}"


@pytest.mark.parametrize("name", EVAL_MODULES)
def test_ac4_old_private_eval_module_can_no_longer_be_imported(name: str):
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(f"{COREF_PACKAGE}._{name}")


def test_ac4_coref_eval_cli_keeps_exactly_its_options():
    import click

    from lang3s.nlp.__main__ import cli

    command = cli.commands["coref-eval"]
    options = {
        param.name: (tuple(param.opts), param.multiple, param.required)
        for param in command.params
        if isinstance(param, click.Option)
    }

    assert options == {
        "dataset": (("--dataset",), False, True),
        "profiles": (("--profile",), True, False),
        "checkpoints": (("--checkpoint",), True, False),
        "neural_backends": (("--neural",), True, False),
        "json_out": (("--json-out",), False, False),
        "top": (("--top",), False, False),
        "parse_only": (("--parse-only",), False, False),
    }
    assert [type(p) for p in command.params if not isinstance(p, click.Option)] == []
