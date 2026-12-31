"""Story 186-models-image: the scripts behind the versioned models image.

`docker/models/sync.sh [SOURCE] [TARGET]` is the container's command. It fills the filestore volume from the image
(criteria 4, 5 and 6), and runs here with `sh` on small fake releases. Interruptions are simulated at every single
`cp`, `mv`, `rm` and `mkdir` it makes, with stubs on PATH.

`docker/models/build.py FILESTORE VERSION [--push IMAGE] [--licenses FILE]` builds the image (criteria 1, 3 and 8), and
runs here against a fake filestore and a stub `docker` that records its arguments and the generated MODELS.md.

What needs a real Docker build (the image's contents, the offline pipeline, pulling on both platforms) is checked by
hand.
"""

import contextlib
import copy
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

MODELS_DIR = Path(__file__).resolve().parents[4] / "docker" / "models"
SYNC = MODELS_DIR / "sync.sh"
BUILD = MODELS_DIR / "build.py"


def _write(root: Path, files: dict[str, bytes]) -> None:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


# --- sync.sh ----------------------------------------------------------------------------------------------------------

BOOKKEEPING = "models/.lang3s-models"
UNCHANGED = "models/embedding/config.json"
WEIGHTS = "models/embedding/model.safetensors"  # Changes in every version, but keeps its size.
HEAD = "models/adapters/phrase_chunk/phrase_chunk_head.pt"  # Changes in every version, size included.

# Starts every model file and every partial copy, so a leftover is recognized wherever it is.
PAYLOAD = b"payload:"

USER_FILES = {
    "analytics.duckdb": b"analytics",
    "models/topic_reducer.npz": b"reducer",
    "models/adapters/mine/mine_head.pt": b"my adapter",
    "models/embedding/my notes.txt": b"in a folder that the image also fills",
    "huggingface/hub/models--someone--llm/refs/main": b"another model",
}

OLD_MTIME_NS = 1_000_000_000 * 10**9


def _snapshot_file(version: int) -> str:
    """A file that only this version has."""
    return f"huggingface/hub/models--a--b/snapshots/{version}/model.bin"


def _files(version: int) -> dict[str, bytes]:
    return {
        UNCHANGED: PAYLOAD + b"config",
        WEIGHTS: PAYLOAD + b"weights %d" % version,
        HEAD: PAYLOAD + b"head" * version,
        _snapshot_file(version): PAYLOAD + b"snapshot %d" % version,
    }


def _release(tmp_path: Path, version: int) -> Path:
    """The image's /models directory for this version."""
    source = tmp_path / f"release-{version}"
    files = _files(version)
    _write(source / "files", files)
    sums = "".join(f"{hashlib.sha256(content).hexdigest()}  {name}\n" for name, content in sorted(files.items()))
    (source / "SHA256SUMS").write_text(sums, encoding="utf-8")
    (source / "VERSION").write_text(f"{version}.0\n", encoding="utf-8")
    return source


def _sync(source: Path, target: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    assert SYNC.is_file(), "docker/models/sync.sh is not implemented"
    return subprocess.run(
        ["sh", str(SYNC), str(source), str(target)],
        env={**os.environ, **(env or {})},
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        umask=0o077,
        start_new_session=True,  # The kill stub signals its whole process group.
    )


def _install(source: Path, target: Path) -> None:
    result = _sync(source, target)
    assert result.returncode == 0, result.stdout + result.stderr


def _volume(target: Path) -> dict[str, bytes]:
    """Every file on the volume except the script's own bookkeeping."""
    return {
        path.relative_to(target).as_posix(): path.read_bytes()
        for path in target.rglob("*")
        if path.is_file() and not path.is_relative_to(target / BOOKKEEPING)
    }


def _assert_complete(target: Path, version: int) -> None:
    """The volume holds exactly this version and the user's files, with no temporary file anywhere."""
    assert _volume(target) == USER_FILES | _files(version)
    leftovers = [p for p in (target / BOOKKEEPING).rglob("*") if p.is_file() and PAYLOAD in p.read_bytes()]
    assert leftovers == []


def _identity(target: Path, names: list[str]) -> dict[str, tuple[int, int]]:
    stats = {name: (target / name).stat() for name in names}
    return {name: (stat.st_ino, stat.st_mtime_ns) for name, stat in stats.items()}


def _age(target: Path, names: list[str]) -> dict[str, tuple[int, int]]:
    """Give the files an old mtime, so that any rewrite shows, and return their identity."""
    for name in names:
        os.utime(target / name, ns=(OLD_MTIME_NS, OLD_MTIME_NS))
    return _identity(target, names)


@pytest.fixture
def volume(tmp_path: Path) -> Path:
    """A filestore volume with the user's files and no models yet."""
    target = tmp_path / "filestore"
    _write(target, USER_FILES)
    return target


def test_fills_an_empty_volume_with_files_everyone_can_read(tmp_path: Path) -> None:
    source = _release(tmp_path, 1)
    (source / "files" / WEIGHTS).chmod(0o600)  # As in the maintainer's filestore.
    target = tmp_path / "filestore"
    target.mkdir()

    _install(source, target)

    assert _volume(target) == _files(1)
    for name in _files(1):
        path = target / name
        assert path.stat().st_mode & 0o444 == 0o444, name
        for folder in list(path.relative_to(target).parents)[:-1]:
            assert (target / folder).stat().st_mode & 0o555 == 0o555, folder


def test_same_version_copies_nothing(tmp_path: Path, volume: Path) -> None:
    source = _release(tmp_path, 1)
    _install(source, volume)
    before = _age(volume, list(_volume(volume)))

    _install(source, volume)

    assert _identity(volume, list(_volume(volume))) == before


def test_newer_version_changes_only_what_differs(tmp_path: Path, volume: Path) -> None:
    _install(_release(tmp_path, 1), volume)
    untouched = [UNCHANGED, *USER_FILES]
    before = _age(volume, untouched)

    _install(_release(tmp_path, 2), volume)

    _assert_complete(volume, 2)
    assert _identity(volume, untouched) == before


def _corrupt_and_ask_for_a_full_check(volume: Path) -> None:
    """Keeps the size, so it takes the full check that backend/README.md documents: delete the `installed` record."""
    (volume / WEIGHTS).write_bytes(_files(2)[WEIGHTS])
    (volume / BOOKKEEPING / "installed").unlink()


@pytest.mark.parametrize(
    "damage",
    [
        pytest.param(lambda volume: (volume / WEIGHTS).unlink(), id="deleted"),
        pytest.param(lambda volume: (volume / WEIGHTS).write_bytes(b""), id="truncated"),
        pytest.param(_corrupt_and_ask_for_a_full_check, id="corrupted"),
    ],
)
def test_same_version_repairs_a_damaged_file(tmp_path: Path, volume: Path, damage: Callable[[Path], object]) -> None:
    source = _release(tmp_path, 1)
    _install(source, volume)
    damage(volume)

    _install(source, volume)

    _assert_complete(volume, 1)


@pytest.mark.parametrize("bad_file", [WEIGHTS, _snapshot_file(2)], ids=["replaces-a-file", "new-file"])
def test_checksum_mismatch_stops_and_the_next_run_repairs(tmp_path: Path, volume: Path, bad_file: str) -> None:
    _install(_release(tmp_path, 1), volume)
    source = _release(tmp_path, 2)
    good = (source / "files" / bad_file).read_bytes()
    (source / "files" / bad_file).write_bytes(good[:-1] + b"?")  # Same size, so only the checksum tells.

    result = _sync(source, volume)

    assert result.returncode == 1, result.stdout + result.stderr
    assert bad_file in result.stdout + result.stderr
    after = _volume(volume)
    assert after.get(bad_file) == _files(1).get(bad_file)
    assert _snapshot_file(1) in after, "an obsolete file was removed before the new version was complete"
    assert after.items() >= USER_FILES.items()

    (source / "files" / bad_file).write_bytes(good)
    _install(source, volume)
    _assert_complete(volume, 2)


def _interrupting_stubs(tmp_path: Path, commands: list[str], action: str) -> Path:
    """Stubs that run the real command, except for call number $INTERRUPT_AT (counted over all of them).

    That call performs `action` instead. An interrupted `cp` first leaves a partial file at its destination.
    """
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for command in commands:
        real = shutil.which(command)
        assert real is not None
        partial = f'[ -d "$dest" ] || printf "{PAYLOAD.decode()}partial" >"$dest"' if command == "cp" else ":"
        stub = stubs / command
        stub.write_text(
            f"""#!/bin/sh
read -r calls <"$STUB_STATE/calls"
calls=$((calls + 1))
echo "$calls" >"$STUB_STATE/calls"
if [ "$calls" -eq "$INTERRUPT_AT" ]; then
    : >"$STUB_STATE/interrupted"
    for dest; do :; done
    {partial}
    {action}
fi
exec {shlex.quote(real)} "$@"
""",
            encoding="utf-8",
        )
        stub.chmod(0o755)
    return stubs


KILL = (["cp", "mv", "rm", "mkdir"], "kill -KILL 0", -signal.SIGKILL)
FAIL = (["cp", "mv"], "exit 1", 1)


@pytest.mark.parametrize(
    ("installed", "interruption", "next_version"),
    [
        pytest.param(1, FAIL, 2, id="failed-copy-then-same-version"),
        pytest.param(1, KILL, 2, id="killed-then-same-version"),
        pytest.param(1, KILL, 3, id="killed-then-newer-version"),
        # Version 1 is still the last complete one, yet some of its files may already be version 2's.
        pytest.param(1, KILL, 1, id="killed-then-back-to-the-old-version"),
        pytest.param(None, KILL, 3, id="killed-first-install-then-newer-version"),
    ],
)
def test_next_run_completes_an_interrupted_copy(
    tmp_path: Path,
    volume: Path,
    installed: int | None,
    interruption: tuple[list[str], str, int],
    next_version: int,
) -> None:
    """Interrupts the installation of version 2 at its first call, then at its second, and so on to its last."""
    commands, action, exit_code = interruption
    stubs = _interrupting_stubs(tmp_path, commands, action)
    releases = {version: _release(tmp_path, version) for version in (1, 2, 3)}
    if installed is not None:
        _install(releases[installed], volume)

    for call in range(1, 200):
        target = tmp_path / f"volume-{call}"
        shutil.copytree(volume, target)
        state = tmp_path / f"state-{call}"
        state.mkdir()
        (state / "calls").write_text("0\n", encoding="utf-8")
        env = {
            "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}",
            "STUB_STATE": str(state),
            "INTERRUPT_AT": str(call),
        }

        result = _sync(releases[2], target, env)

        if not (state / "interrupted").exists():
            assert result.returncode == 0, result.stdout + result.stderr
            assert call > 3, "sync.sh must copy each changed file with cp or mv, or this test interrupts nothing"
            return
        assert result.returncode == exit_code, (call, result.stdout, result.stderr)
        assert _volume(target).items() >= USER_FILES.items(), call
        _install(releases[next_version], target)
        _assert_complete(target, next_version)
    pytest.fail("sync.sh never finished")


def test_a_stop_during_a_copy_exits_at_once(tmp_path: Path, volume: Path) -> None:
    source = _release(tmp_path, 1)
    stubs = _interrupting_stubs(tmp_path, ["cp"], "exec sleep 60")
    (tmp_path / "calls").write_text("0\n", encoding="utf-8")
    path = f"{stubs}{os.pathsep}{os.environ['PATH']}"
    process = subprocess.Popen(
        ["sh", str(SYNC), str(source), str(volume)],
        env={**os.environ, "PATH": path, "STUB_STATE": str(tmp_path), "INTERRUPT_AT": "1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 30
        while not (tmp_path / "interrupted").exists():
            assert process.poll() is None and time.monotonic() < deadline, "the copy never started"
            time.sleep(0.01)
        process.terminate()
        assert process.wait(timeout=20) == 1
    finally:
        # Outside a container, the blocked copy outlives the script.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()

    _install(source, volume)
    _assert_complete(volume, 1)


def test_a_failed_lookup_removes_no_current_file(tmp_path: Path, volume: Path) -> None:
    """`grep` exits 1 for "not found" and 2 for an error, which must not count as "obsolete"."""
    _install(_release(tmp_path, 1), volume)
    source = _release(tmp_path, 2)
    grep = tmp_path / "bin" / "grep"
    _write(tmp_path, {"bin/grep": b"#!/bin/sh\nexit 2\n"})
    grep.chmod(0o755)

    result = _sync(source, volume, {"PATH": f"{grep.parent}{os.pathsep}{os.environ['PATH']}"})

    assert _volume(volume).items() >= (USER_FILES | _files(2)).items()
    assert result.returncode == 1, result.stdout + result.stderr
    _install(source, volume)
    _assert_complete(volume, 2)


# --- build.py ---------------------------------------------------------------------------------------------------------

REQUIRED_FILES = [
    "models/embedding/README.md",
    "models/embedding/config.json",
    "models/embedding/model.safetensors",
    "models/embedding/nli_compressed.pt",
    "models/embedding/tokenizer.json",
    "models/embedding/tokenizer_config.json",
    "models/adapters/phrase_chunk/README.md",
    "models/adapters/phrase_chunk/phrase_chunk.config.json",
    "models/adapters/phrase_chunk/phrase_chunk_head.pt",
    "models/adapters/event_trigger/event_trigger.config.json",
    "models/adapters/event_trigger/event_trigger_head.pt",
]
CUSTOM = ["embedding", "event_trigger", "phrase_chunk"]
HUGGING_FACE = ["knowledgator/gliner-bi-base-v2.0", "BAAI/bge-small-en-v1.5", "biu-nlp/f-coref"]

# Every value is unique, so finding it in MODELS.md means that this very entry was listed.
LICENSES: dict[str, Any] = {
    "models": [
        {
            "name": name,
            "source": f"https://example.com/{name}",
            "license": f"{name}-own-terms",
            "custom": True,
            "base_model": {"name": f"{name}-base", "license": f"{name}-base-terms"},
            "datasets": [
                {"name": f"{name}-data-{i}", "license": f"{name}-data-{i}-terms"} for i in ("first", "second")
            ],
        }
        for name in CUSTOM
    ]
    + [
        {
            "name": name,
            "source": f"https://huggingface.co/{name}",
            "revision": hashlib.sha1(name.encode()).hexdigest(),
            "license": f"{name}-own-terms",
            "license_file": "Apache-2.0.txt",  # In the real docker/models/LICENSES.
        }
        for name in HUGGING_FACE
    ],
    "license_links": {"Terms A": "https://example.com/terms-a", "Terms B": "https://example.com/terms-b"},
}
# Optional, so only one model has it.
LICENSES["models"][0]["teacher"] = {"name": "embedding-teacher", "license": "embedding-teacher-terms"}

DOCKER_STUB = """
import json, os, pathlib, sys

log = pathlib.Path(os.environ["DOCKER_LOG"])
values = [arg.removeprefix("--build-context=").partition("=")[2] for arg in sys.argv[1:]]
files = [pathlib.Path(value) / "MODELS.md" for value in values if value]
notices = [file.read_text(encoding="utf-8") for file in files if file.is_file()]
with log.open("a", encoding="utf-8") as out:
    out.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "notices": notices}) + "\\n")
sys.exit(int(os.environ["DOCKER_EXIT"]))
"""


class Builder:
    """Runs build.py on a fake filestore with a stub `docker` first on PATH."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.filestore = tmp_path / "filestore"
        _write(self.filestore, {name: name.encode() for name in REQUIRED_FILES})
        self.log = tmp_path / "docker.log"
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        (tmp_path / "docker_stub.py").write_text(DOCKER_STUB, encoding="utf-8")
        docker = bin_dir / "docker"
        command = shlex.join([sys.executable, str(tmp_path / "docker_stub.py")])
        docker.write_text(f'#!/bin/sh\nexec {command} "$@"\n', encoding="utf-8")
        docker.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "DOCKER_LOG": str(self.log),
            "DOCKER_EXIT": "0",
        }

    def run(
        self, *options: str, version: str = "1.0", licenses: dict[str, Any] | None = LICENSES
    ) -> subprocess.CompletedProcess[str]:
        """Runs build.py; `licenses=None` uses the repository's own list."""
        assert BUILD.is_file(), "docker/models/build.py is not implemented"
        if licenses is not None:
            path = self.tmp_path / "test-licenses.json"
            path.write_text(json.dumps(licenses), encoding="utf-8")
            options = (*options, "--licenses", str(path))
        return subprocess.run(
            [sys.executable, str(BUILD), str(self.filestore), version, *options],
            cwd=self.tmp_path,
            env=self.env,
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def docker_calls(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.log.read_text("utf-8").splitlines()] if self.log.exists() else []

    def build_call(self) -> dict[str, Any]:
        """The one docker call, asserting that it is a build."""
        calls = self.docker_calls()
        assert [call["argv"][:2] for call in calls] == [["buildx", "build"]]
        return calls[0]


@pytest.fixture
def builder(tmp_path: Path) -> Builder:
    return Builder(tmp_path)


def _values(argv: list[str], *names: str) -> list[str]:
    """The values given to an option, written as `--name value` or `--name=value`."""
    spaced = [value for name, value in zip(argv, argv[1:], strict=False) if name in names]
    return spaced + [arg.partition("=")[2] for arg in argv if arg.partition("=")[0] in names and "=" in arg]


@pytest.mark.parametrize(
    ("options", "tag", "platforms", "output"),
    [
        pytest.param([], "lang3s-models:2026.1-rc_1", set(), "--load", id="local"),
        pytest.param(
            ["--push", "ghcr.io/example/models"],
            "ghcr.io/example/models:2026.1-rc_1",
            {"linux/amd64", "linux/arm64"},
            "--push",
            id="push",
        ),
    ],
)
def test_build_runs_docker_once(
    builder: Builder, options: list[str], tag: str, platforms: set[str], output: str
) -> None:
    result = builder.run(*options, version="2026.1-rc_1")

    assert result.returncode == 0, result.stdout + result.stderr
    call = builder.build_call()
    argv, cwd = call["argv"], Path(call["cwd"])
    assert _values(argv, "--tag", "-t") == [tag]
    assert {name for value in _values(argv, "--platform") for name in value.split(",")} == platforms
    assert {"--load", "--push"} & set(argv) == {output}
    assert [(cwd / file).resolve() for file in _values(argv, "--file", "-f")] == [MODELS_DIR / "Dockerfile"]
    revisions = {model["revision"] for model in LICENSES["models"] if "revision" in model}
    assert {value.partition("=")[2] for value in _values(argv, "--build-arg")} >= {"2026.1-rc_1", *revisions}
    contexts = [(cwd / value.partition("=")[2]).resolve() for value in _values(argv, "--build-context")]
    assert builder.filestore.resolve() in contexts
    assert len(call["notices"]) == 1, "one named build context must hold the generated MODELS.md"


def test_build_fails_when_docker_fails(builder: Builder) -> None:
    builder.env["DOCKER_EXIT"] = "1"

    assert builder.run().returncode != 0
    builder.build_call()


@pytest.mark.parametrize("missing", [REQUIRED_FILES[-1:], REQUIRED_FILES], ids=["one", "all"])
def test_build_names_every_missing_file(builder: Builder, missing: list[str]) -> None:
    for name in missing:
        (builder.filestore / name).unlink()

    result = builder.run()

    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert [name for name in REQUIRED_FILES if name in output] == missing
    assert builder.docker_calls() == []


@pytest.mark.parametrize("version", ["", "1 0", "1/0", "1:0", "é", "1.0\n", ".1", "1" * 129])
def test_build_rejects_a_version_that_is_not_an_image_tag(builder: Builder, version: str) -> None:
    result = builder.run(version=version)

    assert result.returncode in (1, 2), result.stdout + result.stderr
    assert builder.docker_calls() == []


@pytest.mark.parametrize("model", [*CUSTOM, *HUGGING_FACE])
def test_build_stops_when_a_model_is_not_listed(builder: Builder, model: str) -> None:
    licenses = LICENSES | {"models": [entry for entry in LICENSES["models"] if entry["name"] != model]}

    result = builder.run(licenses=licenses)

    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert model in output
    assert builder.docker_calls() == []


@pytest.mark.parametrize(
    ("model", "change", "named"),
    [
        (HUGGING_FACE[0], {"source": None}, ["source"]),
        (HUGGING_FACE[1], {"revision": None}, ["revision"]),
        # Only a full commit hash pins a model.
        (HUGGING_FACE[1], {"revision": "main"}, ["revision"]),
        (HUGGING_FACE[1], {"revision": "5c38ec7"}, ["revision"]),
        (HUGGING_FACE[1], {"revision": "A" * 40}, ["revision"]),
        (HUGGING_FACE[0], {"license_file": None}, ["license_file"]),
        (HUGGING_FACE[1], {"license_file": " "}, ["license_file"]),
        (HUGGING_FACE[2], {"license_file": "no-such-license.txt"}, ["license_file"]),
        (HUGGING_FACE[2], {"license": None}, ["license"]),
        (HUGGING_FACE[2], {"license": "  "}, ["license"]),
        ("embedding", {"source": ""}, ["source"]),
        ("embedding", {"license": None}, ["license"]),
        ("embedding", {"base_model": None}, ["base_model"]),
        ("phrase_chunk", {"base_model": {"license": "terms"}}, ["base_model", "name"]),
        ("phrase_chunk", {"base_model": {"name": "base", "license": ""}}, ["base_model", "license"]),
        ("embedding", {"teacher": {"license": "terms"}}, ["teacher", "name"]),
        ("embedding", {"teacher": {"name": "teacher", "license": " "}}, ["teacher", "license"]),
        ("embedding", {"teacher": {}}, ["teacher"]),
        ("event_trigger", {"datasets": None}, ["datasets"]),
        ("event_trigger", {"datasets": []}, ["datasets"]),
        # The second dataset, so checking only the first is not enough.
        ("embedding", {"datasets": [{"name": "a", "license": "terms"}, {"name": "b"}]}, ["datasets", "license"]),
        ("embedding", {"datasets": [{"name": " ", "license": "terms"}]}, ["datasets", "name"]),
        # A custom model is known by its name, so forgetting the flag does not skip the checks.
        ("phrase_chunk", {"custom": None, "datasets": None}, ["datasets"]),
    ],
)
def test_build_stops_when_a_license_entry_is_missing_or_wrong(
    builder: Builder, model: str, change: dict[str, Any], named: list[str]
) -> None:
    """`change` replaces entries of the model; None removes the entry."""
    licenses = copy.deepcopy(LICENSES)
    entry = next(entry for entry in licenses["models"] if entry["name"] == model)
    entry.update(change)
    for key in [key for key, value in change.items() if value is None]:
        del entry[key]

    result = builder.run(licenses=licenses)

    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert model in output
    # Whole words: "licenses.json" does not name the entry "license".
    assert [word for word in named if not re.search(rf"\b{word}\b", output)] == []
    assert builder.docker_calls() == []


def test_models_md_lists_sources_licenses_and_training_data(builder: Builder) -> None:
    result = builder.run()

    assert result.returncode == 0, result.stdout + result.stderr
    [text] = builder.build_call()["notices"]
    facts = [fact for link in LICENSES["license_links"].items() for fact in link]
    for model in LICENSES["models"]:
        facts += [model["name"], model["source"], model["license"]]
        for part in [*model.get("datasets", []), *(model[key] for key in ("base_model", "teacher") if key in model)]:
            facts += [part["name"], part["license"]]
    assert [fact for fact in facts if fact not in text] == []
    assert text.count("Apache-2.0.txt") >= len(HUGGING_FACE), "each Hugging Face model names its license text"
    sentences = re.split(r"\.\s", " ".join(text.split()) + " ")
    assert any("AGPL" in sentence and re.search(r"\bnot\b", sentence) for sentence in sentences), text


def test_the_shipped_license_list_is_complete(builder: Builder) -> None:
    """By build.py's own rules: every entry is there, revisions are pinned, and the license texts exist."""
    result = builder.run(licenses=None)

    assert result.returncode == 0, result.stdout + result.stderr
    builder.build_call()
