"""Story 190-release-workflow: `docker/release.py`, `docker/install.sh` and `.github/workflows/release.yml`.

The scripts run in a temporary checkout, with stand-ins for `docker`, `curl`, `gh` and `git`. What only GitHub shows
(the images in the registry, the attestations, the GitHub Release) is checked by hand, with a rehearsal and a
pre-release.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[4]
WORKFLOW = REPO / ".github" / "workflows" / "release.yml"

REPOSITORY = "Example-Org/Renamed.App"  # Image names have to be lowercase, addresses on GitHub keep the case.
IMAGES = "ghcr.io/example-org/lang3s"
MODELS_VERSION = "2.3.4"
DOWNLOADS = f"https://github.com/{REPOSITORY}/releases/download/v1.2.0"

# Answers with manifest.json, or like a registry without the image. Records the call, and what DOCKER_CONFIG holds.
DOCKER = """
import json, os, sys
from pathlib import Path

here = Path(__file__).parent
config = Path(os.environ.get("DOCKER_CONFIG", "/missing"))
files = [file.name for file in config.iterdir()] if config.is_dir() else None
with (here / "docker.log").open("a") as log:
    log.write(json.dumps([sys.argv[1:], files]) + "\\n")
manifest = here / "manifest.json"
sys.exit(print(manifest.read_text()) if manifest.is_file() else "denied")
"""

# Serves the files in ./served. Like curl with GitHub, it needs --location to get a file, and without --fail an error
# page counts as a download.
CURL = """
import sys
from pathlib import Path

here = Path(__file__).parent
args, urls, outputs, flags = sys.argv[1:], [], [], set()
while args:
    arg = args.pop(0)
    if arg.startswith("https://"):
        urls.append(arg)
    elif arg == "--output":
        outputs.append(args.pop(0))
    elif arg == "--remote-name":
        outputs.append(None)
    elif arg.startswith("--"):
        flags.add({"--fail": "f", "--fail-with-body": "f", "--location": "L"}.get(arg))
    elif arg.startswith("-"):
        letters, has_output, file = arg[1:].partition("o")
        flags.update(letters)
        if has_output:
            outputs.append(file or args.pop(0))
        elif "O" in letters:
            outputs.append(None)
for number, url in enumerate(urls):
    with (here / "curl.log").open("a") as log:
        log.write(url + "\\n")
    name = url.rpartition("/")[2]
    found = (here / "served" / name).is_file()
    if not found and "f" in flags:
        sys.exit(22)
    content = (here / "served" / name).read_bytes() if found else b"Not Found"
    content = content if "L" in flags else b""
    if number < len(outputs):
        Path(outputs[number] or name).write_bytes(content)
    else:
        sys.stdout.buffer.write(content)
"""

# For the steps of the workflow. Records the call, prints what a test put into NAME.out, and fails when the arguments
# contain the text in NAME.fails.
STAND_IN = """
import json, sys
from pathlib import Path

me = Path(__file__)
with me.with_name(me.name + ".log").open("a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
output, fails = me.with_name(me.name + ".out"), me.with_name(me.name + ".fails")
if fails.is_file() and fails.read_text() in " ".join(sys.argv[1:]):
    sys.exit("failed")
print(output.read_text() if output.is_file() else "", end="")
"""

SHELL_TOOLS = (
    "awk basename bash cat chmod cmp cp cut dirname env grep head ls mkdir mktemp mv rm rmdir sed sh tail tr uname wc"
).split()


def _program(path: Path, code: str, interpreter: str = sys.executable) -> None:
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"#!{interpreter}\n{code}")
    path.chmod(0o755)


def _checkout(root: Path, version: str = "1.2.0", changelog: str | None = None) -> Path:
    """A checkout with only what a release is made from, and a models version that the real one does not have."""
    (root / "docker").mkdir(parents=True)
    for name in ("release.py", "install.sh", "compose.yaml"):
        if not (REPO / "docker" / name).is_file():
            pytest.fail(f"docker/{name} is not implemented")
        shutil.copy(REPO / "docker" / name, root / "docker")
    compose = root / "docker" / "compose.yaml"
    text, count = re.subn(r"(LANG3S_MODELS_VERSION:-)[^}]+", rf"\g<1>{MODELS_VERSION}", compose.read_text())
    assert count == 1
    compose.write_text(text)
    (root / "package.json").write_text(json.dumps({"name": "lang3s", "version": version}))
    (root / "CHANGELOG.md").write_text(f"# Changelog\n\n## {version}\n\n- News.\n" if changelog is None else changelog)
    return root


def _release(root: Path, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    """Runs the script on a machine that is logged in to a registry, with the stand-in as the only `docker`."""
    login = root / "login"
    login.mkdir(exist_ok=True)
    (login / "config.json").write_text('{"auths": {"ghcr.io": {"auth": "c2VjcmV0"}}}')
    _program(root / "bin" / "docker", DOCKER)
    return subprocess.run(
        [sys.executable, str(root / "docker" / "release.py"), *args],
        cwd=root,
        env={"PATH": str(root / "bin"), "HOME": str(root), "DOCKER_CONFIG": str(login)},
        input=stdin,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _log(root: Path, program: str) -> list[str]:
    log = root / "bin" / f"{program}.log"
    return log.read_text().splitlines() if log.is_file() else []


def _assert_refused(result: subprocess.CompletedProcess[str]) -> None:
    assert (result.returncode, result.stdout) == (1, ""), result.stderr
    assert result.stderr.strip() and "Traceback" not in result.stderr


# --- release.py check ---


def _manifest(*platforms: str) -> dict[str, Any]:
    pairs = [platform.split("/") for platform in platforms]
    return {"manifests": [{"platform": {"os": system, "architecture": machine}} for system, machine in pairs]}


@pytest.mark.parametrize("version", ["1.2.0", "1.2.0-rc.1"])
@pytest.mark.parametrize("with_tag", [True, False])
def test_check_prints_the_version_when_anyone_can_download_the_models(tmp_path: Path, version: str, with_tag: bool):
    root = _checkout(tmp_path, version)
    (root / "bin").mkdir()
    manifest = _manifest("linux/amd64", "unknown/unknown", "linux/arm64", "unknown/unknown")
    (root / "bin" / "manifest.json").write_text(json.dumps(manifest))

    result = _release(root, "check", "--owner", "Example-Org", *(["--tag", f"v{version}"] if with_tag else []))

    assert (result.returncode, result.stdout) == (0, f"{version}\n"), result.stderr
    calls = [json.loads(line) for line in _log(root, "docker")]
    assert calls == [[["manifest", "inspect", f"{IMAGES}-models:{MODELS_VERSION}"], []]]  # An empty DOCKER_CONFIG.


@pytest.mark.parametrize(
    "manifest",
    [
        pytest.param(None, id="not published"),
        pytest.param(_manifest("linux/amd64", "unknown/unknown"), id="no arm64"),
        pytest.param(_manifest("windows/amd64", "linux/arm64"), id="amd64 for another system"),
        pytest.param({"schemaVersion": 2, "config": {}, "layers": []}, id="a single image"),
    ],
)
def test_check_refuses_when_the_models_are_not_published_for_both(tmp_path: Path, manifest: dict[str, Any] | None):
    root = _checkout(tmp_path)
    if manifest:
        (root / "bin").mkdir()
        (root / "bin" / "manifest.json").write_text(json.dumps(manifest))

    _assert_refused(_release(root, "check", "--owner", "Example-Org", "--tag", "v1.2.0"))
    assert _log(root, "docker")


@pytest.mark.parametrize(
    ("version", "tag", "changelog"),
    [
        *(pytest.param(version, f"v{version}", None, id=version) for version in ("1.2", "01.2.0", "1.2.0+build.5")),
        pytest.param("1.2.0", "v1.2.1", None, id="tag of another version"),
        pytest.param("1.2.0", "v1.2.0-rc.1", None, id="tag of a pre-release"),
        pytest.param("1.2.0", "1.2.0", None, id="tag without v"),
        pytest.param("1.2.0", "v1.2.0", "## 1.2.0-rc.1\n\n- News.\n", id="no section"),
        pytest.param("1.2.0", "v1.2.0", "## 1.2.0\n\n## 1.1.0\n\n- News.\n", id="empty section"),
        pytest.param("1.2.0", "v1.2.0", "## 1.2.0 - 2026-12-29\n\n", id="empty section at the end"),
    ],
)
def test_check_refuses_a_wrong_release_before_it_calls_docker(
    tmp_path: Path, version: str, tag: str, changelog: str | None
):
    root = _checkout(tmp_path, version, changelog)

    _assert_refused(_release(root, "check", "--owner", "Example-Org", "--tag", tag))
    assert not _log(root, "docker")


# --- release.py notes, is-latest and files ---


@pytest.mark.parametrize(
    ("version", "notes"),
    [
        ("1.2.0", "### Added\n\n- Final.\n\n### Fixed\n\n- A bug."),
        ("1.2.0-rc.1", "- Candidate."),
        ("1.1.0", "- Oldest."),
    ],
)
def test_notes_prints_the_section_of_exactly_this_version(tmp_path: Path, version: str, notes: str):
    changelog = (
        "# Changelog\n\nAll releases.\n\n"
        "## 1.2.0-rc.10\n\n- Late candidate.\n\n"
        "## 1.2.0-rc.1 - 2026-12-01\n\n- Candidate.\n\n"
        "## 1.2.0 - 2026-12-29\n\n### Added\n\n- Final.\n\n### Fixed\n\n- A bug.\n\n"
        "## 1.1.0\n\n- Oldest.\n"
    )
    result = _release(_checkout(tmp_path, version, changelog), "notes")
    assert (result.returncode, result.stdout.strip()) == (0, notes), result.stderr


@pytest.mark.parametrize(
    ("version", "tags", "latest"),
    [
        pytest.param("1.0.0", [], "true", id="first release"),
        pytest.param("1.10.0", ["v1.9.0", "v1.10.0", "v1.2.11"], "true", id="newest"),
        pytest.param("1.9.0", ["v1.10.0", "v1.9.0"], "false", id="fix for an older release"),
        pytest.param("1.2.0", ["v1.3.0-rc.1", "nightly", "v9", "v2.0.0.1"], "true", id="no newer final release"),
        pytest.param("1.2.0-rc.1", ["v1.1.0", "v1.2.0-rc.1"], "false", id="pre-release"),
    ],
)
def test_is_latest_only_for_the_newest_final_release(tmp_path: Path, version: str, tags: list[str], latest: str):
    result = _release(_checkout(tmp_path, version), "is-latest", stdin="".join(f"{tag}\n" for tag in tags))
    assert (result.returncode, result.stdout) == (0, f"{latest}\n"), result.stderr


def _release_files(root: Path) -> Path:
    result = _release(root, "files", "--repository", REPOSITORY, "--out", str(root / "out"))
    assert result.returncode == 0, result.stderr
    return root / "out"


def _pin_images(node: Any) -> None:
    """Replaces our images in a parsed Compose file by the exact ones that the release 1.2.0 should name."""
    if isinstance(node, dict):
        if ours := re.match(r"ghcr\.io/[^/]+/lang3s-(\w+):", str(node.get("image"))):
            versions = {"backend": "1.2.0", "frontend": "1.2.0", "postgres": "1.2.0", "models": MODELS_VERSION}
            node["image"] = f"{IMAGES}-{ours[1]}:{versions[ours[1]]}"
        for value in node.values():
            _pin_images(value)


def test_files_pins_the_images_and_changes_nothing_else(tmp_path: Path):
    root = _checkout(tmp_path)
    out = _release_files(root)

    assert {file.name for file in out.iterdir()} == {"install.sh", "compose.yaml", "SHA256SUMS"}
    assert os.access(out / "install.sh", os.X_OK)
    sums = [re.split(r" [ *]", line) for line in (out / "SHA256SUMS").read_text().splitlines()]
    expected_sums = [
        [hashlib.sha256((out / name).read_bytes()).hexdigest(), name] for name in ("compose.yaml", "install.sh")
    ]
    assert sorted(sums, key=lambda pair: pair[-1]) == expected_sums

    expected = yaml.safe_load((root / "docker" / "compose.yaml").read_text())
    _pin_images(expected)
    assert yaml.safe_load((out / "compose.yaml").read_text()) == expected


@pytest.mark.parametrize("repository", ['a/b"; echo x; "', "a/$(id)", "name", "a/b/c", "a/b\n"])
def test_files_refuses_what_is_not_a_repository(tmp_path: Path, repository: str):
    root = _checkout(tmp_path)
    _assert_refused(_release(root, "files", "--repository", repository, "--out", str(root / "out")))
    assert not list((root / "out").glob("*"))


# --- install.sh ---


def _install(root: Path, script: Path, *args: str, sha_tool: str = "sha256sum") -> subprocess.CompletedProcess[str]:
    """Runs the script in root/home, with the stand-in for curl and only one program for checksums."""
    _program(root / "bin" / "curl", CURL)
    for name in (*SHELL_TOOLS, sha_tool):
        if program := shutil.which(name, path=f"{os.environ['PATH']}:/usr/bin:/bin:/sbin"):
            # A tool may be a wrapper that needs the machine's PATH. Shells would pass that on to the script.
            path = "" if name in ("bash", "env", "sh") else f'PATH="{os.environ["PATH"]}" '
            _program(root / "bin" / name, f'{path}exec "{program}" "$@"\n', "/bin/sh")
        elif name == sha_tool:
            pytest.skip(f"this machine has no {name}")
    (root / "home").mkdir(exist_ok=True)
    return subprocess.run(
        [str(script), *args],
        cwd=root / "home",
        env={"PATH": str(root / "bin"), "HOME": str(root / "home"), "TMPDIR": str(root)},
        stdin=subprocess.DEVNULL,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _published(root: Path) -> tuple[Path, Path]:
    """The released install.sh, and the folder from which `curl` serves the release."""
    out = _release_files(_checkout(root))
    served = root / "bin" / "served"
    shutil.copytree(out, served)
    return out / "install.sh", served


@pytest.mark.parametrize(("sha_tool", "args"), [("sha256sum", []), ("shasum", ["my folder"])])
def test_install_downloads_the_compose_file_of_its_own_release(tmp_path: Path, sha_tool: str, args: list[str]):
    script, served = _published(tmp_path)

    result = _install(tmp_path, script, *args, sha_tool=sha_tool)

    assert result.returncode == 0, result.stderr
    installed = tmp_path / "home" / (args[0] if args else "lang3s") / "compose.yaml"
    assert installed.read_bytes() == (served / "compose.yaml").read_bytes()
    assert sorted(_log(tmp_path, "curl")) == [f"{DOWNLOADS}/SHA256SUMS", f"{DOWNLOADS}/compose.yaml"]


@pytest.mark.parametrize(
    ("file", "content"),
    [
        pytest.param("compose.yaml", None, id="no compose.yaml"),
        pytest.param("SHA256SUMS", None, id="no SHA256SUMS"),
        pytest.param("compose.yaml", "services: {}\n", id="another compose.yaml"),
        pytest.param("SHA256SUMS", f"{'0' * 64}  install.sh\n", id="compose.yaml not in SHA256SUMS"),
    ],
)
@pytest.mark.parametrize("sha_tool", ["sha256sum", "shasum"])
def test_install_leaves_no_unchecked_compose_file(tmp_path: Path, sha_tool: str, file: str, content: str | None):
    script, served = _published(tmp_path)
    (served / file).unlink()
    if content is not None:
        (served / file).write_text(content)

    assert _install(tmp_path, script, sha_tool=sha_tool).returncode != 0
    assert _log(tmp_path, "curl")
    assert not (tmp_path / "home" / "lang3s" / "compose.yaml").exists()


def test_install_does_not_replace_an_installed_compose_file(tmp_path: Path):
    script, _ = _published(tmp_path)
    installed = tmp_path / "home" / "lang3s" / "compose.yaml"
    installed.parent.mkdir(parents=True)
    installed.write_text("name: mine\n")

    assert _install(tmp_path, script).returncode != 0
    assert installed.read_text() == "name: mine\n"


def test_install_from_the_source_code_downloads_nothing(tmp_path: Path):
    script = _checkout(tmp_path) / "docker" / "install.sh"
    script.chmod(0o755)

    assert _install(tmp_path, script).returncode != 0
    assert not _log(tmp_path, "curl")


# --- release.yml ---


def _workflow_text() -> str:
    if not WORKFLOW.is_file():
        pytest.fail(".github/workflows/release.yml is not implemented")
    return WORKFLOW.read_text()


def _workflow() -> dict[Any, Any]:
    return yaml.safe_load(_workflow_text())


def _evaluate(expression: str, **contexts: Any) -> Any:
    """Evaluates a GitHub expression. Fails on always() and the like, which would run a job after a failure."""
    expression = re.sub(r"^\s*\$\{\{(.*)\}\}\s*$", r"\1", expression, flags=re.DOTALL).strip()
    expression = re.sub(r"!(?!=)", " not ", expression.replace("&&", " and ").replace("||", " or "))
    functions = {"startsWith": lambda text, start: str(text).startswith(start), "success": lambda: True}
    return eval(expression, {"__builtins__": {}}, functions | contexts)


def _run_text(job: dict[str, Any]) -> str:
    """The commands of a job, with every option written as `--name value` on one line."""
    runs = "\n".join(step.get("run", "") for step in job["steps"])
    return " ".join(runs.replace("\\\n", " ").replace("=", " ").split())


def test_runs_for_version_tags_and_by_hand():
    triggers = _workflow()[True]  # YAML reads the key `on` as true.
    assert set(triggers) == {"push", "workflow_dispatch"}
    assert triggers["push"] == {"tags": ["v*"]}


@pytest.mark.parametrize(
    ("event", "ref_type", "ref_name", "jobs"),
    [
        ("push", "tag", "v1.2.0", {"version", "build", "test", "publish", "release"}),
        ("workflow_dispatch", "branch", "main", {"version", "build", "test"}),
        ("workflow_dispatch", "tag", "v1.2.0", {"version", "build", "test"}),
    ],
)
def test_only_a_pushed_tag_publishes(event: str, ref_type: str, ref_name: str, jobs: set[str]):
    ref = f"refs/{'tags' if ref_type == 'tag' else 'heads'}/{ref_name}"
    github = SimpleNamespace(event_name=event, ref=ref, ref_type=ref_type, ref_name=ref_name)
    found = _workflow()["jobs"]
    assert {name for name, job in found.items() if _evaluate(str(job.get("if", "success()")), github=github)} == jobs


@pytest.mark.parametrize(
    ("job", "earlier"),
    [
        ("build", {"version"}),
        ("test", {"version", "build"}),
        ("publish", {"version", "build", "test"}),
        ("release", {"version", "build", "test", "publish"}),
    ],
)
def test_nothing_is_published_before_every_check_has_passed(job: str, earlier: set[str]):
    jobs = _workflow()["jobs"]
    found: set[str] = set()
    waiting = [job]
    while waiting:
        needs = jobs[waiting.pop()].get("needs", [])
        new = {needs} if isinstance(needs, str) else set(needs)
        waiting += new - found
        found |= new
    assert found == earlier


def test_only_the_publishing_jobs_can_write():
    workflow = _workflow()
    assert workflow["permissions"] == {"contents": "read"}
    writers: dict[str, set[str]] = {}
    for name, job in workflow["jobs"].items():
        for scope, access in job.get("permissions", {}).items():
            if access == "write":
                writers.setdefault(scope, set()).add(name)
    assert writers == {
        "packages": {"build", "publish"},
        "contents": {"release"},
        "id-token": {"publish"},
        "attestations": {"publish"},
    }


@pytest.mark.parametrize("name", ["build", "test"])
def test_builds_and_tests_each_architecture_on_its_own_kind_of_machine(name: str):
    job = _workflow()["jobs"][name]
    matrix = job["strategy"]["matrix"]
    entries = matrix.get("include") or [{"arch": arch} for arch in matrix["arch"]]
    runners = {entry["arch"]: _evaluate(job["runs-on"], matrix=SimpleNamespace(**entry)) for entry in entries}
    assert set(runners) == {"amd64", "arm64"}
    assert {arch for arch, runner in runners.items() if runner.endswith("-arm")} == {"arm64"}


def test_checks_the_release_first_and_the_images_before_publishing():
    jobs = _workflow()["jobs"]
    assert "docker/release.py check" in _run_text(jobs["version"])
    checks = _run_text(jobs["test"])
    assert "docker/check_stack.py" in checks
    assert "trivy" in checks
    for option in ("--exit-code 1", "--severity CRITICAL", "--ignore-unfixed"):
        assert option in checks


def test_uses_no_token_of_its_own_and_names_no_repository():
    workflow = _workflow_text()
    assert set(re.findall(r"\bsecrets\s*[.\[]\s*['\"]?\w+", workflow)) <= {"secrets.GITHUB_TOKEN"}
    for text in (workflow, *((REPO / "docker" / name).read_text() for name in ("release.py", "install.sh"))):
        assert not re.search("dbracewell|lang3s-refactor", text, re.IGNORECASE)


# --- The scripts in release.yml ---

DIGESTS = {part: f"sha256:{digit * 64}" for part, digit in (("backend", "a"), ("frontend", "b"), ("postgres", "c"))}


def _run_step(root: Path, job_name: str, *commands: str, version: str, ref: str) -> subprocess.CompletedProcess[str]:
    """Runs the script of the one step in the job that has these commands, like GitHub does for `shell: bash`."""
    job = _workflow()["jobs"][job_name]
    [step] = [step for step in job["steps"] if all(command in step.get("run", "") for command in commands)]
    ref_type = "tag" if ref.startswith("refs/tags/") else "branch"
    contexts = {
        "github": {"ref_name": ref.split("/", 2)[2], "ref": ref, "ref_type": ref_type, "repository": REPOSITORY},
        "needs": {"version": {"outputs": {"version": version, "images": IMAGES}}},
        "steps": {"index": {"outputs": DIGESTS}},
        "secrets": {"GITHUB_TOKEN": "token"},
    }
    known = vars(json.loads(json.dumps(contexts), object_hook=lambda values: SimpleNamespace(**values)))
    env = {
        name: re.sub(r"\$\{\{.*?\}\}", lambda found: str(_evaluate(found[0], **known)), str(value))
        for name, value in (job.get("env", {}) | step.get("env", {})).items()
    }
    for name in ("docker", "gh", "git"):
        _program(root / "bin" / name, STAND_IN)
    _program(root / "bin" / "python3", f'exec "{sys.executable}" "$@"\n', "/bin/sh")
    (root / "step.sh").write_text(step["run"])
    (root / "temp").mkdir()
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(root / "step.sh")],
        cwd=root,
        env={
            "PATH": f"{root / 'bin'}:{os.environ['PATH']}",
            "HOME": str(root),
            "RUNNER_TEMP": str(root / "temp"),
            "GITHUB_OUTPUT": str(root / "output"),
            "GITHUB_REPOSITORY": REPOSITORY,
            "GITHUB_REPOSITORY_OWNER": REPOSITORY.partition("/")[0],
            "GITHUB_REF": ref,
            "GITHUB_REF_NAME": contexts["github"]["ref_name"],
            "GITHUB_REF_TYPE": ref_type,
        }
        | env,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _calls(root: Path, program: str, *command: str) -> list[list[str]]:
    """The arguments of the calls that start with `command`, with `--name=value` as two words."""
    calls = [json.loads(line) for line in _log(root, program)]
    return [
        [word for arg in call for word in (arg.split("=", 1) if arg.startswith("--") else [arg])]
        for call in calls
        if call[: len(command)] == list(command)
    ]


def _option(call: list[str], name: str) -> str:
    return call[call.index(name) + 1]


@pytest.mark.parametrize(
    ("ref", "succeeds"), [("refs/tags/v1.2.0", True), ("refs/tags/v1.2.1", False), ("refs/heads/main", True)]
)
def test_version_step_compares_a_pushed_tag_with_the_version(tmp_path: Path, ref: str, succeeds: bool):
    root = _checkout(tmp_path)
    (root / "bin").mkdir()
    (root / "bin" / "docker.out").write_text(json.dumps(_manifest("linux/amd64", "linux/arm64")))

    result = _run_step(root, "version", "docker/release.py check", version="", ref=ref)

    assert (result.returncode == 0) == succeeds, result.stderr
    if succeeds:
        assert set((root / "output").read_text().splitlines()) == {"version=1.2.0", f"images={IMAGES}"}


NEWEST = pytest.param("1.2.0", "v1.1.0\nv1.2.0\n", True, id="newest")
PRE_RELEASE = pytest.param("1.2.0-rc.1", "v1.1.0\nv1.2.0-rc.1\n", False, id="pre-release")
OLDER = pytest.param("1.1.1", "v1.1.1\nv1.2.0\n", False, id="fix for an older release")


@pytest.mark.parametrize(("version", "tags", "latest"), [NEWEST, PRE_RELEASE, OLDER])
def test_release_step_marks_the_release_and_attaches_its_files(tmp_path: Path, version: str, tags: str, latest: bool):
    root = _checkout(tmp_path, version, f"## 9.9.9\n\n- Other.\n\n## {version}\n\n- News.\n")
    (root / "bin").mkdir()
    (root / "bin" / "git.out").write_text(tags)
    (root / "bin" / "gh.fails").write_text("release view")  # There is no release yet.

    result = _run_step(root, "release", "gh release create", version=version, ref=f"refs/tags/v{version}")

    assert result.returncode == 0, result.stderr
    [call] = _calls(root, "gh", "release", "create")
    assert call[2] == f"v{version}"
    assert _option(call, "--latest") == str(latest).lower()
    assert _option(call, "--prerelease") == str("-" in version).lower()
    notes = _option(call, "--notes-file")
    assert Path(notes).read_text().strip() == "- News."
    files = [Path(word).name for word in call if word != notes and Path(word).is_file()]
    assert sorted(files) == ["SHA256SUMS", "compose.yaml", "install.sh"]


@pytest.mark.parametrize(
    ("version", "tags", "moves", "unverified"),
    [
        *(pytest.param(*case.values, None, id=case.id) for case in (NEWEST, PRE_RELEASE, OLDER)),
        *(pytest.param("1.2.0", "v1.2.0\n", False, part, id=f"{part} not verified") for part in DIGESTS),
    ],
)
def test_publish_step_moves_latest_only_to_verified_images_of_the_newest_release(
    tmp_path: Path, version: str, tags: str, moves: bool, unverified: str | None
):
    root = _checkout(tmp_path, version)
    (root / "bin").mkdir()
    (root / "bin" / "git.out").write_text(tags)
    if unverified:
        (root / "bin" / "gh.fails").write_text(f"{IMAGES}-{unverified}@")

    commands = ("docker/release.py is-latest", "imagetools")
    result = _run_step(root, "publish", *commands, version=version, ref=f"refs/tags/v{version}")

    assert (result.returncode == 0) == (unverified is None), result.stderr
    images = {f"{IMAGES}-{part}:latest": f"{IMAGES}-{part}@{digest}" for part, digest in DIGESTS.items()}
    moved = [(_option(call, "--tag"), call[-1]) for call in _calls(root, "docker", "buildx", "imagetools", "create")]
    assert sorted(moved) == (sorted(images.items()) if moves else [])
    if unverified is None:
        verified = {word for call in _calls(root, "gh", "attestation", "verify") for word in call if "://" in word}
        assert verified == {f"oci://{image}" for image in images.values()}
