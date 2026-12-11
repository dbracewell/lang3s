"""Story 102-topic-worker-reset-on-delete-all, review fix C1: the topic package exports ``REDUCER_FILE_NAME`` cheaply.

The services ``reset`` module only needs the reducer file name, so ``from lang3s.nlp.pipeline.topic import
REDUCER_FILE_NAME`` must not load the topic model's heavy libraries. ``Lang3sTopicModel`` is still exported from the
package, loaded lazily on first access.

Each check runs in a fresh subprocess so modules already imported by pytest or other tests can't hide a leak.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

HEAVY_MODULES = ["numpy", "sklearn", "hnswlib", "pydantic_ai", "torch", "spacy"]

# Imports REDUCER_FILE_NAME from the package and prints its value and which heavy modules (argv[1]) were loaded.
_CONSTANT_SCRIPT = """
import json, sys
from lang3s.nlp.pipeline.topic import REDUCER_FILE_NAME
heavy = json.loads(sys.argv[1])
print("@@RESULT@@" + json.dumps({
    "value": REDUCER_FILE_NAME,
    "leaked": [m for m in heavy if m in sys.modules],
}))
"""

# After a bare package import, prints __all__, whether both names appear in dir(), and which heavy modules loaded.
_SURFACE_SCRIPT = """
import json, sys
import lang3s.nlp.pipeline.topic as topic
heavy = json.loads(sys.argv[1])
names = dir(topic)
print("@@RESULT@@" + json.dumps({
    "all": list(topic.__all__),
    "in_dir": [n for n in ("REDUCER_FILE_NAME", "Lang3sTopicModel") if n in names],
    "leaked": [m for m in heavy if m in sys.modules],
}))
"""

# Prints whether the package's lazily loaded Lang3sTopicModel and REDUCER_FILE_NAME match the model module's.
_IDENTITY_SCRIPT = """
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

# Prints the exception type raised when reading an attribute the topic package does not define.
_UNKNOWN_ATTR_SCRIPT = """
import json
import lang3s.nlp.pipeline.topic as topic
try:
    topic.definitely_not_a_real_attribute
    result = None
except AttributeError as exc:
    result = {"type": "AttributeError", "message": str(exc)}
except BaseException as exc:
    result = {"type": type(exc).__name__, "message": str(exc)}
print("@@RESULT@@" + json.dumps(result))
"""


def _run(tmp_path: Path, script: str, *args: str) -> object:
    """Run ``script`` in a fresh interpreter isolated from host config and return its JSON result."""
    env = dict(os.environ)
    env["ROOT_DIR"] = str(tmp_path / "does-not-exist")
    env.pop("LANG3S_ENV_FILE", None)
    workdir = tmp_path / "cwd"
    workdir.mkdir(exist_ok=True)
    proc = subprocess.run(
        [sys.executable, "-c", script, *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=workdir,
        timeout=120,
    )
    assert proc.returncode == 0, f"script exited {proc.returncode}:\n{proc.stderr[-4000:]}"
    marker = [line for line in proc.stdout.splitlines() if line.startswith("@@RESULT@@")]
    assert marker, f"script printed no result:\n{proc.stderr[-4000:]}"
    return json.loads(marker[-1].removeprefix("@@RESULT@@"))


def test_c1_importing_reducer_file_name_loads_no_heavy_library(tmp_path: Path):
    result = _run(tmp_path, _CONSTANT_SCRIPT, json.dumps(HEAVY_MODULES))

    assert isinstance(result, dict)
    assert result["value"] == "topic_reducer.npz"
    assert result["leaked"] == [], f"importing REDUCER_FILE_NAME loaded {result['leaked']}"


def test_c1_bare_package_import_loads_no_heavy_library_and_keeps_its_public_names(tmp_path: Path):
    result = _run(tmp_path, _SURFACE_SCRIPT, json.dumps(HEAVY_MODULES))

    assert isinstance(result, dict)
    assert sorted(result["all"]) == ["Lang3sTopicModel", "REDUCER_FILE_NAME"]
    assert sorted(result["in_dir"]) == ["Lang3sTopicModel", "REDUCER_FILE_NAME"]
    assert result["leaked"] == [], f"importing lang3s.nlp.pipeline.topic loaded {result['leaked']}"


def test_c1_lang3s_topic_model_is_still_exported_and_matches_the_model_module(tmp_path: Path):
    result = _run(tmp_path, _IDENTITY_SCRIPT)

    assert result == {
        "same_class": True,
        "attr_same_class": True,
        "is_class": True,
        "model_constant": "topic_reducer.npz",
        "package_constant": "topic_reducer.npz",
    }


def test_c1_unknown_attribute_raises_attribute_error(tmp_path: Path):
    result = _run(tmp_path, _UNKNOWN_ATTR_SCRIPT)

    assert isinstance(result, dict)
    assert result["type"] == "AttributeError"
    assert "definitely_not_a_real_attribute" in result["message"]
