"""Stories 002 and 019: GitHub runs lint, typecheck, and tests on every pull request push.

These tests load ``.github/workflows/ci.yml`` and the root ``package.json`` and assert each acceptance criterion of
``backlog/002-ci-pr-checks.md`` and ``backlog/019-ci-parallel-jobs.md``. Story 019 splits the single CI job into three
parallel jobs (Lint, Typecheck, Test), restores Playwright browsers from a cache in the Test job, lets only one job save
the uv cache, and skips draft pull requests. Every story 002 guarantee still holds, now applied to every job. The tests
fail if the workflow file is missing.
"""

import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

# tests -> repo -> packages -> backend -> repo root
REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_DIR = REPO_ROOT / "backend"
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
PACKAGE_JSON_PATH = REPO_ROOT / "package.json"
FRONTEND_LOCKFILE = REPO_ROOT / "frontend" / "pnpm-lock.yaml"
REPO_PKG_DIR = BACKEND_DIR / "packages" / "repo"
AGENTS_MD = REPO_ROOT / "AGENTS.md"

# Root package.json scripts as they were when the story was approved. Later stories may add scripts, but none of these
# entries may change or be removed.
EXISTING_ROOT_SCRIPTS = {
    "dev": "dekit mprocs --config mprocs.yaml",
    "uv": "uv --directory backend",
    "test": "pnpm run test:backend && pnpm run test:frontend",
    "test:backend": "pnpm --filter @lang3s/backend test",
    "test:frontend": "pnpm --filter @lang3s/frontend test",
    "lint": "pnpm run lint:backend && pnpm run lint:frontend && pnpm run check-deps",
    "lint:backend": "pnpm --filter @lang3s/backend lint",
    "lint:frontend": "pnpm --filter @lang3s/frontend lint",
    "check-deps": "pnpm --filter @lang3s/backend check-deps && pnpm --filter @lang3s/frontend check-deps",
    "mutate": "scripts/mutate.sh",
}

# Story 019: the three parallel jobs, their display names, and the gate command each one runs.
JOB_KEYS = ("lint", "typecheck", "test")
JOB_NAMES = {"lint": "Lint", "typecheck": "Typecheck", "test": "Test"}
GATE_COMMANDS = {"lint": "pnpm run lint", "typecheck": "pnpm run typecheck", "test": "pnpm test"}
PLAYWRIGHT_CACHE_PATH = "~/.cache/ms-playwright"

SHA_PINNED_USES = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./-]+)?@[0-9a-f]{40}$")
USES_LINE = re.compile(r"^\s*(?:-\s+)?uses:\s*(?P<ref>[^\s#]+)\s*(?:#\s*(?P<comment>.*\S))?\s*$")
STEP_OUTPUT_REF = re.compile(r"steps\.(?P<id>[A-Za-z0-9_-]+)\.outputs\.(?P<name>[A-Za-z0-9_-]+)")
LOCKFILE_PLAYWRIGHT_KEY = re.compile(r"^\s+'?playwright@(?P<version>\d+\.\d+\.\d+)'?:", re.MULTILINE)


# --------------------------------------------------------------------------------------------------------------------
# Loaders and helpers
# --------------------------------------------------------------------------------------------------------------------


def load_workflow(path: Path) -> dict[str, Any]:
    """Load a workflow YAML file, failing the test (not erroring) when it is missing."""
    if not path.is_file():
        pytest.fail(f"CI workflow file is missing: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        pytest.fail(f"CI workflow is not a YAML mapping: {path}")
    return data


# The fixtures below never raise: a pytest.fail inside a fixture is reported as an ERROR, not a FAILED test. When the
# workflow file is missing they return an empty mapping / string, and every test that uses them asserts on content
# (or calls require_workflow) so it FAILS with a clear message instead.


@pytest.fixture
def workflow() -> dict[str, Any]:
    if not WORKFLOW_PATH.is_file():
        return {}
    data = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


@pytest.fixture
def workflow_text() -> str:
    return WORKFLOW_PATH.read_text(encoding="utf-8") if WORKFLOW_PATH.is_file() else ""


def require_workflow() -> None:
    load_workflow(WORKFLOW_PATH)


@pytest.fixture(scope="module")
def package_json() -> dict[str, Any]:
    return json.loads(PACKAGE_JSON_PATH.read_text(encoding="utf-8"))


def triggers(wf: dict[str, Any]) -> Any:
    # PyYAML (YAML 1.1) parses a bare `on:` key as boolean True.
    if "on" in wf:
        return wf["on"]
    return wf.get(True)


def jobs(wf: dict[str, Any]) -> dict[str, dict[str, Any]]:
    found = wf.get("jobs")
    assert isinstance(found, dict) and found, "the workflow defines no jobs"
    return found


def job(wf: dict[str, Any], key: str) -> dict[str, Any]:
    found = jobs(wf)
    assert key in found, f"no `{key}` job; the workflow's jobs are {sorted(found)}"
    assert isinstance(found[key], dict), f"job `{key}` is not a mapping"
    return found[key]


def job_steps(wf: dict[str, Any], key: str) -> list[dict[str, Any]]:
    found = job(wf, key).get("steps")
    assert isinstance(found, list) and found, f"job `{key}` has no steps"
    return found


def all_steps(wf: dict[str, Any]) -> list[tuple[str, int, dict[str, Any]]]:
    """Every (job key, step index, step) across all jobs actually defined in the workflow."""
    return [(key, i, s) for key in jobs(wf) for i, s in enumerate(job(wf, key).get("steps") or [])]


def action_name(step: dict[str, Any]) -> str | None:
    uses = step.get("uses")
    if not isinstance(uses, str):
        return None
    return uses.split("@", 1)[0].lower()


def find_action_steps(wf: dict[str, Any], key: str, name: str) -> list[tuple[int, dict[str, Any]]]:
    return [(i, s) for i, s in enumerate(job_steps(wf, key)) if action_name(s) == name.lower()]


def _normalize_dir(d: str) -> str:
    d = d.strip().strip("'\"")
    if d.startswith("./"):
        d = d[2:]
    d = d.rstrip("/")
    return d or "."


def step_commands(step: dict[str, Any]) -> list[tuple[str, str]]:
    """Return (cwd, command) pairs for a run step, relative to the repo root.

    Splits on newlines, ``&&`` and ``;``, follows ``cd <dir>``, and maps ``pnpm --dir <d>`` / ``pnpm -C <d>`` to the
    cwd ``<d>`` so equivalent ways of running a command in ``frontend/`` are treated the same.
    """
    run = step.get("run")
    if not isinstance(run, str):
        return []
    cwd = _normalize_dir(str(step.get("working-directory", ".")))
    out: list[tuple[str, str]] = []
    for line in run.splitlines():
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        for part in re.split(r"&&|;", line):
            cmd = " ".join(part.split())
            if not cmd:
                continue
            if cmd.startswith("cd "):
                target = _normalize_dir(cmd[3:])
                cwd = target if cwd == "." else _normalize_dir(f"{cwd}/{target}")
                continue
            effective_cwd = cwd
            tokens = cmd.split(" ")
            if tokens[0] == "pnpm" and len(tokens) >= 3 and tokens[1] in ("--dir", "-C"):
                effective_cwd = _normalize_dir(tokens[2])
                cmd = " ".join(["pnpm", *tokens[3:]])
            out.append((effective_cwd, cmd))
    return out


def all_commands(wf: dict[str, Any], key: str) -> list[tuple[int, str, str]]:
    return [(i, cwd, cmd) for i, s in enumerate(job_steps(wf, key)) for cwd, cmd in step_commands(s)]


def command_step_indices(wf: dict[str, Any], key: str, command: str, cwd: str = ".") -> list[int]:
    return [i for i, c_cwd, cmd in all_commands(wf, key) if cmd == command and c_cwd == cwd]


def _is_install(cmd: str) -> bool:
    return cmd.startswith("pnpm install") or cmd.startswith("pnpm uv sync")


def first_install_index(wf: dict[str, Any], key: str) -> int:
    idx = [i for i, _, cmd in all_commands(wf, key) if _is_install(cmd)]
    assert idx, f"no install step found in job `{key}`"
    return min(idx)


def _condition(value: Any) -> str:
    """Normalize an `if:` value: collapse whitespace and drop an optional ${{ }} wrapper."""
    text = " ".join(str(value).split())
    if text.startswith("${{") and text.endswith("}}"):
        text = text[3:-2].strip()
    return text


def playwright_invocation(cmd: str) -> tuple[str, list[str]] | None:
    """Return (subcommand, args) for a command that runs the playwright CLI, else None."""
    tokens = cmd.split(" ")
    if "playwright" not in tokens:
        return None
    i = tokens.index("playwright")
    if i + 1 >= len(tokens):
        return ("", [])
    return (tokens[i + 1], tokens[i + 2 :])


def playwright_steps(wf: dict[str, Any], key: str) -> list[tuple[int, dict[str, Any], list[tuple[str, list[str]]]]]:
    out = []
    for i, s in enumerate(job_steps(wf, key)):
        calls = [inv for _, cmd in step_commands(s) if (inv := playwright_invocation(cmd)) is not None]
        if calls:
            out.append((i, s, calls))
    return out


def _is_browser_download(calls: list[tuple[str, list[str]]]) -> bool:
    return any(sub == "install" for sub, _ in calls)


def _cache_paths(step: dict[str, Any]) -> list[str]:
    path = (step.get("with") or {}).get("path")
    if not isinstance(path, str):
        return []
    return [p.strip() for p in path.splitlines() if p.strip()]


def playwright_cache_step(wf: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    found = [
        (i, s)
        for i, s in enumerate(job_steps(wf, "test"))
        if action_name(s) == "actions/cache" and PLAYWRIGHT_CACHE_PATH in _cache_paths(s)
    ]
    assert len(found) == 1, f"expected exactly one actions/cache step in Test caching {PLAYWRIGHT_CACHE_PATH}"
    return found[0]


def playwright_version_step(wf: dict[str, Any]) -> tuple[int, dict[str, Any], str]:
    """The earlier Test step whose output the Playwright cache key uses. Returns (index, step, output name)."""
    cache_idx, cache = playwright_cache_step(wf)
    key = str((cache.get("with") or {}).get("key", ""))
    steps = job_steps(wf, "test")
    for m in STEP_OUTPUT_REF.finditer(key):
        for i, s in enumerate(steps[:cache_idx]):
            if s.get("id") == m.group("id") and "pnpm-lock.yaml" in str(s.get("run", "")):
                return i, s, m.group("name")
    pytest.fail(f"the Playwright cache key {key!r} uses no output of an earlier step that reads pnpm-lock.yaml")


def lockfile_playwright_version(text: str) -> str:
    versions = set(LOCKFILE_PLAYWRIGHT_KEY.findall(text))
    assert len(versions) == 1, f"expected one playwright@<version> key in the lockfile, got {sorted(versions)}"
    return versions.pop()


def exec_version_step(step: dict[str, Any], root: Path, work: Path) -> tuple[subprocess.CompletedProcess[str], str]:
    """Run the version step's real script under GitHub's bash flags, with `root` as the repo checkout.

    The script and the GITHUB_OUTPUT file go in the scratch dir `work` (a pytest tmp_path), never next to `root`, so a
    run against the real checkout leaves nothing outside it. The script runs with its working-directory inside `root`.
    Returns the finished process and the GITHUB_OUTPUT contents.
    """
    work.mkdir(parents=True, exist_ok=True)
    output = work / "github_output_version"
    output.write_text("")
    script = work / "version_step.sh"
    script.write_text(str(step["run"]))
    cwd = root / _normalize_dir(str(step.get("working-directory", ".")))
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        cwd=cwd,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "GITHUB_OUTPUT": str(output)},
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return result, output.read_text()


def run_version_step(step: dict[str, Any], root: Path, output_name: str, work: Path) -> str:
    """Run the version step (see exec_version_step), require success, and return its single `output_name` value."""
    result, written = exec_version_step(step, root, work)
    assert result.returncode == 0, f"the version step failed ({result.returncode}): {result.stderr[-2000:]}"
    lines = [ln for ln in written.splitlines() if ln.startswith(f"{output_name}=")]
    assert len(lines) == 1, f"expected one {output_name}= output, got {written!r}"
    return lines[0].removeprefix(f"{output_name}=").strip()


def fake_checkout(tmp_path: Path, lockfile: str) -> Path:
    """A minimal checkout under tmp_path whose frontend/pnpm-lock.yaml is `lockfile`."""
    root = tmp_path / "checkout"
    (root / "frontend").mkdir(parents=True)
    (root / "frontend" / "pnpm-lock.yaml").write_text(lockfile, encoding="utf-8")
    return root


# --------------------------------------------------------------------------------------------------------------------
# Story 002, criterion 6: the test loads ci.yml and package.json, and fails if the workflow file is missing.
# --------------------------------------------------------------------------------------------------------------------


def test_c6_loader_fails_the_test_when_workflow_file_is_missing(tmp_path: Path):
    """AC6: test_ci_workflow.py fails (not skips or errors) if the workflow file is missing."""
    with pytest.raises(pytest.fail.Exception, match="missing"):
        load_workflow(tmp_path / ".github" / "workflows" / "ci.yml")


def test_c6_workflow_file_exists_and_parses():
    """AC6: .github/workflows/ci.yml exists and is a YAML mapping with jobs."""
    wf = load_workflow(WORKFLOW_PATH)
    assert "jobs" in wf


def test_c6_root_package_json_loads(package_json: dict[str, Any]):
    """AC6: the root package.json is loaded."""
    assert package_json["name"] == "lang3s"


# --------------------------------------------------------------------------------------------------------------------
# Story 019 AC7 (story 002 AC1): triggers, permissions, secrets, concurrency, SHA-pinned actions, for every job.
# --------------------------------------------------------------------------------------------------------------------


def test_c1_triggers_only_on_pull_request_to_main(workflow: dict[str, Any]):
    """019 AC7: triggers only on pull_request events whose base branch is main."""
    on = triggers(workflow)
    assert isinstance(on, dict), f"`on:` must be a mapping restricting pull_request to main, got {on!r}"
    assert set(on.keys()) == {"pull_request"}, f"unexpected triggers: {sorted(map(str, on.keys()))}"
    pr = on["pull_request"]
    assert isinstance(pr, dict), "pull_request must restrict branches to main"
    assert pr.get("branches") == ["main"]
    assert "branches-ignore" not in pr


def test_c1_never_pull_request_target_or_push(workflow: dict[str, Any], workflow_text: str):
    """019 AC7: never pull_request_target or push."""
    require_workflow()
    on = triggers(workflow)
    keys = set(on.keys()) if isinstance(on, dict) else set(on if isinstance(on, list) else [on])
    assert "pull_request_target" not in keys
    assert "push" not in keys
    assert "pull_request_target" not in workflow_text


def test_c1_top_level_permissions_contents_read(workflow: dict[str, Any]):
    """019 AC7: sets top-level permissions: contents: read."""
    assert workflow.get("permissions") == {"contents": "read"}


def test_c1_no_job_widens_permissions(workflow: dict[str, Any]):
    """019 AC7 (security): no job overrides the read-only token with write access."""
    require_workflow()
    for name, j in jobs(workflow).items():
        perms = j.get("permissions")
        if perms is None:
            continue
        if isinstance(perms, str):
            assert perms not in ("write-all",), f"job {name} grants {perms}"
        else:
            assert "write" not in perms.values(), f"job {name} grants write permissions: {perms}"


def test_c1_references_no_secrets(workflow_text: str):
    """019 AC7: references no secrets.*"""
    require_workflow()
    assert not re.search(r"\bsecrets\s*(\.|\[)", workflow_text), "workflow references secrets"


def _assert_pr_concurrency(conc: Any, where: str) -> None:
    assert isinstance(conc, dict), f"{where} concurrency must be a mapping with group and cancel-in-progress"
    group = conc.get("group")
    assert isinstance(group, str), f"{where} concurrency has no group"
    assert re.search(r"github\.event\.pull_request\.number|github\.event\.number", group), group
    assert conc.get("cancel-in-progress") is True, f"{where} concurrency must cancel in progress"


def test_c1_concurrency_keyed_on_pr_number_and_cancels_in_progress(workflow: dict[str, Any]):
    """019 AC7: top-level concurrency group keyed on the pull request number with cancel-in-progress: true."""
    _assert_pr_concurrency(workflow.get("concurrency"), "top-level")


def test_s019_ac7_job_level_concurrency_is_also_per_pull_request(workflow: dict[str, Any]):
    """019 AC7: a job that defines its own concurrency also keys it on the PR number and cancels in progress."""
    require_workflow()
    for name, j in jobs(workflow).items():
        if "concurrency" in j:
            _assert_pr_concurrency(j["concurrency"], f"job `{name}`")


def test_c1_every_uses_is_pinned_to_full_sha_with_tag_comment(workflow: dict[str, Any], workflow_text: str):
    """019 AC7: every uses: in every job pins a full 40-character commit SHA, with the release tag in a comment."""
    parsed_uses = [s["uses"] for _, _, s in all_steps(workflow) if "uses" in s]
    parsed_uses += [j["uses"] for j in jobs(workflow).values() if "uses" in j]
    assert parsed_uses, "workflow uses no actions (expected setup-node, pnpm, and uv actions)"

    lines = [m for m in (USES_LINE.match(line) for line in workflow_text.splitlines()) if m]
    assert sorted(m.group("ref") for m in lines) == sorted(parsed_uses), "every uses: must be on its own line"

    for m in lines:
        ref = m.group("ref")
        assert SHA_PINNED_USES.match(ref), f"`{ref}` is not pinned to a full 40-character commit SHA"
        comment = m.group("comment")
        assert comment and re.match(r"^v?\d+(\.\d+)*", comment), f"`{ref}` has no release tag comment: {comment!r}"


def test_c1_sha_regex_rejects_tags_and_short_shas():
    """019 AC7 (guard on the check itself): tags, branches and short SHAs are not accepted as pins."""
    assert SHA_PINNED_USES.match("actions/checkout@" + "a" * 40)
    assert not SHA_PINNED_USES.match("actions/checkout@v4")
    assert not SHA_PINNED_USES.match("actions/checkout@main")
    assert not SHA_PINNED_USES.match("actions/checkout@" + "a" * 39)
    assert not SHA_PINNED_USES.match("actions/checkout@" + "A" * 40)


@pytest.mark.parametrize("key", JOB_KEYS)
def test_s019_ac7_every_job_has_a_30_minute_timeout(workflow: dict[str, Any], key: str):
    """019 AC7: every job has a 30-minute timeout."""
    assert job(workflow, key).get("timeout-minutes") == 30


# --------------------------------------------------------------------------------------------------------------------
# Story 019 AC1: three parallel jobs, Lint, Typecheck, and Test, each running its own gate command.
# --------------------------------------------------------------------------------------------------------------------


def test_s019_ac1_exactly_three_jobs_lint_typecheck_test(workflow: dict[str, Any]):
    """019 AC1: the workflow defines exactly the jobs lint, typecheck, and test."""
    require_workflow()
    assert sorted(jobs(workflow)) == sorted(JOB_KEYS)


@pytest.mark.parametrize("key", JOB_KEYS)
def test_s019_ac1_job_display_names(workflow: dict[str, Any], key: str):
    """019 AC1: the jobs are named Lint, Typecheck, and Test."""
    assert job(workflow, key).get("name") == JOB_NAMES[key]


def test_s019_ac1_no_job_needs_another(workflow: dict[str, Any]):
    """019 AC1: no `needs:` between jobs, so all three start at once."""
    require_workflow()
    assert sorted(jobs(workflow)) == sorted(JOB_KEYS), "expected the three jobs lint, typecheck, and test"
    with_needs = sorted(name for name, j in jobs(workflow).items() if "needs" in j)
    assert not with_needs, f"jobs with needs: {with_needs}"


@pytest.mark.parametrize("command", sorted(GATE_COMMANDS.values()))
def test_s019_ac1_each_gate_command_runs_exactly_once_in_the_workflow(workflow: dict[str, Any], command: str):
    """019 AC1: each gate command runs exactly once across all jobs, so no job repeats another job's gate."""
    require_workflow()
    hits = [(key, i) for key in jobs(workflow) for i in command_step_indices(workflow, key, command, ".")]
    assert len(hits) == 1, f"`{command}` must run exactly once from the repo root, found in {hits}"


@pytest.mark.parametrize("key", JOB_KEYS)
def test_s019_ac1_each_job_runs_its_own_gate_as_its_own_step_after_installs(workflow: dict[str, Any], key: str):
    """019 AC1: Lint runs pnpm run lint, Typecheck runs pnpm run typecheck, Test runs pnpm test, after the installs."""
    command = GATE_COMMANDS[key]
    idx = command_step_indices(workflow, key, command, ".")
    assert len(idx) == 1, f"job `{key}` must run `{command}` exactly once from the repo root, found in steps {idx}"
    cmds = [cmd for _, cmd in step_commands(job_steps(workflow, key)[idx[0]])]
    assert cmds == [command], f"`{command}` must be its own step, but that step runs {cmds}"
    installs = [i for i, _, cmd in all_commands(workflow, key) if _is_install(cmd)]
    assert installs and max(installs) < idx[0], f"`{command}` must run after every install step in job `{key}`"
    others = [c for k, c in GATE_COMMANDS.items() if k != key]
    stray = [cmd for _, _, cmd in all_commands(workflow, key) if cmd in others]
    assert not stray, f"job `{key}` runs another job's gate: {stray}"


# --------------------------------------------------------------------------------------------------------------------
# Story 019 AC7 (story 002 AC2): every job runs on ubuntu-latest with Node 24, pnpm, uv + Python 3.12, locked installs.
# --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("key", JOB_KEYS)
def test_c2_job_on_ubuntu_latest(workflow: dict[str, Any], key: str):
    """019 AC7: every job runs on ubuntu-latest."""
    assert job(workflow, key).get("runs-on") == "ubuntu-latest"


@pytest.mark.parametrize("key", JOB_KEYS)
def test_c2_checks_out_the_repo(workflow: dict[str, Any], key: str):
    """019 AC7: every job checks out the code before setting anything up."""
    found = find_action_steps(workflow, key, "actions/checkout")
    assert found, f"no actions/checkout step in job `{key}`"
    assert found[0][0] < first_install_index(workflow, key)


def test_s019_ac7_every_checkout_does_not_persist_credentials(workflow: dict[str, Any]):
    """019 AC7 (security): in every job, the checkout step sets persist-credentials: false, so the token is not left
    in .git/config for later steps."""
    require_workflow()
    assert sorted(jobs(workflow)) == sorted(JOB_KEYS), "expected the three jobs lint, typecheck, and test"
    for key in jobs(workflow):
        found = find_action_steps(workflow, key, "actions/checkout")
        assert found, f"no actions/checkout step in job `{key}`"
        for i, step in found:
            value = (step.get("with") or {}).get("persist-credentials")
            assert value is False or value == "false", (
                f"job `{key}` step {i}: checkout must set persist-credentials: false, got {value!r}"
            )


@pytest.mark.parametrize("key", JOB_KEYS)
def test_c2_sets_up_node_24(workflow: dict[str, Any], key: str):
    """019 AC7: every job sets up Node 24."""
    found = find_action_steps(workflow, key, "actions/setup-node")
    assert len(found) == 1, f"expected exactly one actions/setup-node step in job `{key}`"
    idx, step = found[0]
    version = str((step.get("with") or {}).get("node-version", ""))
    assert re.fullmatch(r"24(\.x)?", version), f"node-version must be 24, got {version!r}"
    assert idx < first_install_index(workflow, key)


@pytest.mark.parametrize("key", JOB_KEYS)
def test_c2_sets_up_pnpm_from_package_manager_field(workflow: dict[str, Any], package_json: dict[str, Any], key: str):
    """019 AC7: every job sets up pnpm from the root packageManager field (no hard-coded version)."""
    assert package_json["packageManager"].startswith("pnpm@")
    found = find_action_steps(workflow, key, "pnpm/action-setup")
    corepack = [i for i, _, cmd in all_commands(workflow, key) if cmd == "corepack enable"]
    assert found or corepack, f"pnpm is not set up in job `{key}` (pnpm/action-setup or corepack enable)"
    for idx, step in found:
        with_ = step.get("with") or {}
        assert "version" not in with_, "pnpm version must come from packageManager, not the workflow"
        assert idx < first_install_index(workflow, key)
    for idx in corepack:
        assert idx < first_install_index(workflow, key)


@pytest.mark.parametrize("key", JOB_KEYS)
def test_c2_sets_up_uv_with_python_312(workflow: dict[str, Any], key: str):
    """019 AC7: every job sets up uv with Python 3.12."""
    uv_steps = find_action_steps(workflow, key, "astral-sh/setup-uv")
    assert len(uv_steps) == 1, f"expected exactly one astral-sh/setup-uv step in job `{key}`"
    python_steps = uv_steps + find_action_steps(workflow, key, "actions/setup-python")
    versions = [str((s.get("with") or {}).get("python-version", "")) for _, s in python_steps]
    assert "3.12" in versions, f"Python 3.12 is not configured, got {versions}"
    assert all(v in ("", "3.12") for v in versions), f"only Python 3.12 may be configured, got {versions}"
    assert uv_steps[0][0] < first_install_index(workflow, key)


@pytest.mark.parametrize("key", JOB_KEYS)
def test_c2_frozen_lockfile_install_in_repo_root(workflow: dict[str, Any], key: str):
    """019 AC7: every job installs with pnpm install --frozen-lockfile in the repo root."""
    assert command_step_indices(workflow, key, "pnpm install --frozen-lockfile", "."), all_commands(workflow, key)


@pytest.mark.parametrize("key", JOB_KEYS)
def test_c2_frozen_lockfile_install_in_frontend(workflow: dict[str, Any], key: str):
    """019 AC7: every job installs with pnpm install --frozen-lockfile in frontend/."""
    assert command_step_indices(workflow, key, "pnpm install --frozen-lockfile", "frontend"), all_commands(
        workflow, key
    )


def test_c2_no_unfrozen_pnpm_install(workflow: dict[str, Any]):
    """019 AC7: every pnpm install in every job uses --frozen-lockfile."""
    require_workflow()
    for key in jobs(workflow):
        for _, cwd, cmd in all_commands(workflow, key):
            if cmd.startswith("pnpm install") or cmd.startswith("pnpm i "):
                assert "--frozen-lockfile" in cmd.split(" "), f"unfrozen install in job `{key}`, {cwd}: {cmd}"


@pytest.mark.parametrize("key", JOB_KEYS)
def test_c2_uv_sync_all_packages_locked(workflow: dict[str, Any], key: str):
    """019 AC7: every job installs with pnpm uv sync --all-packages --locked from the repo root."""
    matches = [
        (cwd, cmd)
        for _, cwd, cmd in all_commands(workflow, key)
        if cmd.startswith("pnpm uv sync") and {"--all-packages", "--locked"} <= set(cmd.split(" "))
    ]
    assert matches, all_commands(workflow, key)
    assert all(cwd == "." for cwd, _ in matches), "pnpm uv sync must run from the repo root"


# --------------------------------------------------------------------------------------------------------------------
# Story 019 AC7 (story 002 AC3): failures fail the job.
# --------------------------------------------------------------------------------------------------------------------


def test_c3_no_step_or_job_continues_on_error(workflow: dict[str, Any]):
    """019 AC7: any step that exits non-zero fails its job (no continue-on-error anywhere)."""
    require_workflow()
    for name, j in jobs(workflow).items():
        assert "continue-on-error" not in j or j["continue-on-error"] is False, f"job {name}"
    for key, _, step in all_steps(workflow):
        assert "continue-on-error" not in step or step["continue-on-error"] is False, (key, step)


def test_c3_no_commands_swallow_failures(workflow: dict[str, Any]):
    """019 AC7: no run step in any job masks a non-zero exit (|| true, || exit 0, set +e)."""
    require_workflow()
    for key, _, step in all_steps(workflow):
        run = step.get("run")
        if not isinstance(run, str):
            continue
        assert not re.search(r"\|\|\s*(true|:|exit\s+0)\b|\|\|\s*:\s*$", run, re.MULTILINE), (key, run)
        assert not re.search(r"\bset\s+\+e\b", run), (key, run)


# --------------------------------------------------------------------------------------------------------------------
# Story 019 AC3: only the Test job installs Playwright browsers and generates the throwaway auth values.
# --------------------------------------------------------------------------------------------------------------------

AUTH_MARKERS = ("openssl rand", "BETTER_AUTH_SECRET", "ADMIN_PASSPHRASE", "SYSTEM_KEY")


def _auth_steps(wf: dict[str, Any], key: str) -> list[int]:
    return [
        i
        for i, s in enumerate(job_steps(wf, key))
        if isinstance(s.get("run"), str) and any(m in s["run"] for m in AUTH_MARKERS)
    ]


@pytest.mark.parametrize("key", ["lint", "typecheck"])
def test_s019_ac3_lint_and_typecheck_have_no_playwright(workflow: dict[str, Any], key: str):
    """019 AC3: Lint and Typecheck never install Playwright browsers or system deps, nor cache them."""
    pw = [i for i, _, _ in playwright_steps(workflow, key)]
    assert not pw, f"job `{key}` runs playwright in steps {pw}"
    cached = [i for i, s in enumerate(job_steps(workflow, key)) if PLAYWRIGHT_CACHE_PATH in _cache_paths(s)]
    assert not cached, f"job `{key}` caches Playwright browsers in steps {cached}"


@pytest.mark.parametrize("key", ["lint", "typecheck"])
def test_s019_ac3_lint_and_typecheck_generate_no_auth_values(workflow: dict[str, Any], key: str):
    """019 AC3: Lint and Typecheck do not generate the throwaway auth values."""
    assert not _auth_steps(workflow, key), f"job `{key}` generates auth values"


def test_s019_ac3_test_job_installs_playwright_before_tests(workflow: dict[str, Any]):
    """019 AC3: the Test job installs Playwright (browsers --with-deps) before pnpm test."""
    test_idx = command_step_indices(workflow, "test", "pnpm test", ".")
    assert len(test_idx) == 1, "the Test job must run `pnpm test` exactly once"
    downloads = [
        i
        for i, _, calls in playwright_steps(workflow, "test")
        if any(sub == "install" and "--with-deps" in args for sub, args in calls)
    ]
    assert len(downloads) == 1, "the Test job needs exactly one `playwright install --with-deps` step"
    assert downloads[0] < test_idx[0]


def test_s019_ac3_test_job_generates_auth_values_before_tests(workflow: dict[str, Any]):
    """019 AC3: the Test job generates random throwaway auth values (openssl rand) before pnpm test."""
    test_idx = command_step_indices(workflow, "test", "pnpm test", ".")
    assert len(test_idx) == 1, "the Test job must run `pnpm test` exactly once"
    auth = _auth_steps(workflow, "test")
    assert len(auth) == 1, f"expected one auth values step in the Test job, got {auth}"
    run = job_steps(workflow, "test")[auth[0]]["run"]
    for marker in AUTH_MARKERS:
        assert marker in run, f"the auth values step does not set {marker}"
    assert "GITHUB_ENV" in run
    assert auth[0] < test_idx[0]


# --------------------------------------------------------------------------------------------------------------------
# Story 019 AC4: the Test job restores Playwright browsers from a cache keyed on the lockfile's playwright version.
# --------------------------------------------------------------------------------------------------------------------


def test_s019_ac4_test_job_caches_playwright_browsers(workflow: dict[str, Any]):
    """019 AC4: an actions/cache step (SHA-pinned) caches ~/.cache/ms-playwright and has an id."""
    _, cache = playwright_cache_step(workflow)
    assert SHA_PINNED_USES.match(str(cache.get("uses", ""))), cache.get("uses")
    assert cache.get("id"), "the Playwright cache step needs an id so later steps can read cache-hit"


def test_s019_ac4_cache_key_uses_playwright_version_from_lockfile(workflow: dict[str, Any]):
    """019 AC4: the cache key includes the output of an earlier step that reads frontend/pnpm-lock.yaml."""
    idx, step, _ = playwright_version_step(workflow)
    cache_idx, _ = playwright_cache_step(workflow)
    assert idx < cache_idx
    assert step.get("id")


def test_s019_ac4_version_step_outputs_the_real_lockfile_playwright_version(workflow: dict[str, Any], tmp_path: Path):
    """019 AC4: running the version step's real script against the real lockfile outputs its playwright version.
    Its scratch files go in tmp_path, so nothing is written outside the checkout."""
    _, step, output_name = playwright_version_step(workflow)
    expected = lockfile_playwright_version(FRONTEND_LOCKFILE.read_text(encoding="utf-8"))
    value = run_version_step(step, REPO_ROOT, output_name, tmp_path / "work")
    assert value in (expected, f"playwright@{expected}"), f"expected playwright@{expected}, got {value!r}"


def test_s019_ac4_version_step_reads_the_lockfile_not_a_hardcoded_version(workflow: dict[str, Any], tmp_path: Path):
    """019 AC4: the version follows frontend/pnpm-lock.yaml (a different version changes the key), and it reads
    playwright@, not playwright-core@ or @playwright/test@."""
    _, step, output_name = playwright_version_step(workflow)
    root = fake_checkout(
        tmp_path,
        "lockfileVersion: '9.0'\n\n"
        "importers:\n\n  .:\n    devDependencies:\n      '@playwright/test':\n"
        "        specifier: ^9.7.1\n        version: 9.7.1\n\n"
        "packages:\n\n"
        "  '@playwright/test@9.7.1':\n    resolution: {integrity: sha512-a}\n\n"
        "  playwright-core@1.2.3:\n    resolution: {integrity: sha512-b}\n\n"
        "  playwright@9.8.7:\n    resolution: {integrity: sha512-c}\n\n"
        "snapshots:\n\n"
        "  playwright-core@1.2.3: {}\n\n"
        "  playwright@9.8.7:\n    dependencies:\n      playwright-core: 1.2.3\n",
    )
    assert lockfile_playwright_version((root / "frontend" / "pnpm-lock.yaml").read_text()) == "9.8.7"
    value = run_version_step(step, root, output_name, tmp_path / "work")
    assert value in ("9.8.7", "playwright@9.8.7"), f"expected playwright@9.8.7, got {value!r}"


def test_s019_ac4_version_step_fails_without_a_playwright_key(workflow: dict[str, Any], tmp_path: Path):
    """019 AC4: a lockfile with only playwright-core@ and @playwright/test@ keys (no playwright@) makes the version
    step exit non-zero and write no non-empty version, so the cache is never keyed on a wrong or empty version."""
    _, step, output_name = playwright_version_step(workflow)
    root = fake_checkout(
        tmp_path,
        "lockfileVersion: '9.0'\n\n"
        "packages:\n\n"
        "  '@playwright/test@9.7.1':\n    resolution: {integrity: sha512-a}\n\n"
        "  playwright-core@1.2.3:\n    resolution: {integrity: sha512-b}\n\n"
        "snapshots:\n\n"
        "  '@playwright/test@9.7.1':\n    dependencies:\n      playwright-core: 1.2.3\n\n"
        "  playwright-core@1.2.3: {}\n",
    )
    result, written = exec_version_step(step, root, tmp_path / "work")
    assert result.returncode != 0, f"the version step must fail when there is no playwright@ key, wrote {written!r}"
    values = [
        ln.removeprefix(f"{output_name}=").strip() for ln in written.splitlines() if ln.startswith(f"{output_name}=")
    ]
    assert not any(values), f"the version step must not write a non-empty {output_name}=, wrote {written!r}"


def test_s019_ac4_version_step_reads_a_quoted_playwright_key(workflow: dict[str, Any], tmp_path: Path):
    """019 AC4: a quoted package key (`  'playwright@9.8.7':`) is still read, and outputs 9.8.7."""
    _, step, output_name = playwright_version_step(workflow)
    root = fake_checkout(
        tmp_path,
        "lockfileVersion: '9.0'\n\n"
        "packages:\n\n"
        "  '@playwright/test@9.7.1':\n    resolution: {integrity: sha512-a}\n\n"
        "  'playwright-core@1.2.3':\n    resolution: {integrity: sha512-b}\n\n"
        "  'playwright@9.8.7':\n    resolution: {integrity: sha512-c}\n",
    )
    value = run_version_step(step, root, output_name, tmp_path / "work")
    assert value in ("9.8.7", "playwright@9.8.7"), f"expected playwright@9.8.7, got {value!r}"


def test_s019_ac4_system_deps_installed_only_on_cache_hit(workflow: dict[str, Any]):
    """019 AC4: exactly one Test step runs `playwright install-deps`, gated on the changes gate AND a cache hit of the
    ms-playwright cache step, so a hit still gets the OS packages the cache does not hold."""
    _, cache = playwright_cache_step(workflow)
    cache_id = cache.get("id")
    assert cache_id, "the Playwright cache step needs an id"
    install_deps = [
        (i, s) for i, s, calls in playwright_steps(workflow, "test") if any(sub == "install-deps" for sub, _ in calls)
    ]
    assert len(install_deps) == 1, f"expected exactly one `playwright install-deps` step, got steps {install_deps}"
    clauses = [c.strip() for c in _condition(install_deps[0][1].get("if", "")).split("&&")]
    gate = "steps.changes.outputs.code == 'true'"
    hit = f"steps.{cache_id}.outputs.cache-hit == 'true'"
    assert gate in clauses, f"the install-deps step must be gated on `{gate}`, got {clauses}"
    assert hit in clauses, f"the install-deps step must run only on `{hit}`, got {clauses}"


def test_s019_ac4_browser_download_only_on_cache_miss(workflow: dict[str, Any]):
    """019 AC4: `playwright install --with-deps` runs only when the cache misses; a hit runs only install-deps."""
    cache_idx, cache = playwright_cache_step(workflow)
    miss = f"steps.{cache.get('id')}.outputs.cache-hit != 'true'"
    pw = playwright_steps(workflow, "test")
    downloads = [(i, s) for i, s, calls in pw if _is_browser_download(calls)]
    assert len(downloads) == 1, "expected exactly one Playwright browser download step in the Test job"
    assert miss in _condition(downloads[0][1].get("if", "")), f"the browser download must be gated on `{miss}`"

    on_hit = [(i, calls) for i, s, calls in pw if miss not in _condition(s.get("if", ""))]
    assert on_hit, "no `playwright install-deps` step runs on a cache hit, so system deps would be missing"
    for i, calls in on_hit:
        assert all(sub == "install-deps" for sub, _ in calls), f"step {i} runs on a cache hit but runs {calls}"


def test_s019_ac4_cache_restored_before_installs_and_installs_before_tests(workflow: dict[str, Any]):
    """019 AC4: the cache step precedes both Playwright install steps, which precede pnpm test."""
    cache_idx, _ = playwright_cache_step(workflow)
    test_idx = command_step_indices(workflow, "test", "pnpm test", ".")
    assert len(test_idx) == 1, "the Test job must run `pnpm test` exactly once"
    pw = [i for i, _, _ in playwright_steps(workflow, "test")]
    assert len(pw) >= 2, f"expected a browser download step and an install-deps step, got steps {pw}"
    assert all(cache_idx < i < test_idx[0] for i in pw), (cache_idx, pw, test_idx)


def test_s019_ac4_lockfile_parser_reads_only_playwright_key():
    """Guard on the AC4 check itself: the expected version comes from the playwright@ key only."""
    text = "packages:\n\n  '@playwright/test@2.0.0':\n    x: 1\n\n  playwright-core@3.0.0:\n\n  playwright@4.5.6:\n"
    assert lockfile_playwright_version(text) == "4.5.6"


# --------------------------------------------------------------------------------------------------------------------
# Story 019 AC5: at most one job (Test) saves the uv cache; the others still restore it.
# --------------------------------------------------------------------------------------------------------------------


def _uv_with(wf: dict[str, Any], key: str) -> dict[str, Any]:
    found = find_action_steps(wf, key, "astral-sh/setup-uv")
    assert len(found) == 1, f"expected exactly one astral-sh/setup-uv step in job `{key}`"
    return found[0][1].get("with") or {}


def _is_false(value: Any) -> bool:
    return str(value).strip().lower() == "false"


def test_s019_ac5_only_the_test_job_saves_the_uv_cache(workflow: dict[str, Any]):
    """019 AC5: every setup-uv step except the Test job's sets save-cache: false."""
    require_workflow()
    assert sorted(jobs(workflow)) == sorted(JOB_KEYS), "expected the three jobs lint, typecheck, and test"
    savers = sorted(key for key in JOB_KEYS if not _is_false(_uv_with(workflow, key).get("save-cache")))
    assert savers == ["test"], f"exactly one job (test) may save the uv cache, got {savers}"


@pytest.mark.parametrize("key", JOB_KEYS)
def test_s019_ac5_every_job_still_restores_the_uv_cache(workflow: dict[str, Any], key: str):
    """019 AC5: no job disables the uv cache (enable-cache: false) or its restore (restore-cache: false), so Lint and
    Typecheck still restore it."""
    with_ = _uv_with(workflow, key)
    assert not _is_false(with_.get("enable-cache")), f"job `{key}` disables the uv cache"
    assert not _is_false(with_.get("restore-cache")), f"job `{key}` disables restoring the uv cache"


# --------------------------------------------------------------------------------------------------------------------
# Story 019 AC6: drafts run no job; marking ready for review starts all three.
# --------------------------------------------------------------------------------------------------------------------


def test_s019_ac6_triggers_on_ready_for_review(workflow: dict[str, Any]):
    """019 AC6: pull_request types include ready_for_review along with opened, synchronize, and reopened."""
    on = triggers(workflow)
    assert isinstance(on, dict) and isinstance(on.get("pull_request"), dict), "pull_request must be a mapping"
    types = on["pull_request"].get("types")
    assert isinstance(types, list), "pull_request.types must list the event types"
    assert {"opened", "synchronize", "reopened", "ready_for_review"} <= set(types), types


# --------------------------------------------------------------------------------------------------------------------
# Story 002 AC4: root typecheck script, no existing script changes.
# --------------------------------------------------------------------------------------------------------------------


def test_c4_root_typecheck_script_runs_backend_then_frontend(package_json: dict[str, Any]):
    """AC4: typecheck runs pnpm --filter @lang3s/backend typecheck and then pnpm --filter @lang3s/frontend check."""
    script = package_json["scripts"].get("typecheck")
    assert isinstance(script, str), "root package.json has no typecheck script"
    parts = [" ".join(p.split()) for p in script.split("&&")]
    assert parts == ["pnpm --filter @lang3s/backend typecheck", "pnpm --filter @lang3s/frontend check"]


def test_c4_no_existing_root_script_changes(package_json: dict[str, Any]):
    """AC4: no existing script changes. typecheck must be present; other additions are allowed, but every script in
    EXISTING_ROOT_SCRIPTS must still exist with exactly the same command."""
    scripts = package_json["scripts"]
    assert "typecheck" in scripts, "root package.json has no typecheck script"
    missing = sorted(name for name in EXISTING_ROOT_SCRIPTS if name not in scripts)
    changed = {
        name: {"expected": expected, "actual": scripts[name]}
        for name, expected in EXISTING_ROOT_SCRIPTS.items()
        if name in scripts and scripts[name] != expected
    }
    assert not missing and not changed, f"existing root scripts were altered; missing: {missing}, changed: {changed}"


# AC4's "exits 0" and AC5's "check-deps succeeds" are not re-run here: CI's Typecheck job and the
# check-deps call inside `pnpm run lint` already run those commands, so running them from pytest
# only duplicated minutes of work on every CI run.


# --------------------------------------------------------------------------------------------------------------------
# Story 002 AC5: backend/packages/repo is a test-only uv workspace member.
# --------------------------------------------------------------------------------------------------------------------


def _requirement_name(req: str) -> str:
    m = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", req)
    assert m, req
    return re.sub(r"[-_.]+", "-", m.group(1)).lower()


def test_c5_repo_pyproject_is_named_lang3s_repo_and_not_a_package():
    """AC5: pyproject.toml named lang3s-repo with [tool.uv] package = false."""
    pyproject = REPO_PKG_DIR / "pyproject.toml"
    assert pyproject.is_file(), f"missing {pyproject}"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    assert data["project"]["name"] == "lang3s-repo"
    assert data["tool"]["uv"]["package"] is False


def test_c5_repo_pyproject_declares_pyyaml():
    """AC5: lang3s-repo declares pyyaml."""
    pyproject = REPO_PKG_DIR / "pyproject.toml"
    assert pyproject.is_file(), f"missing {pyproject}"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    deps = [_requirement_name(d) for d in data["project"].get("dependencies", [])]
    assert "pyyaml" in deps


def test_c5_repo_has_tests_and_no_src():
    """AC5: a tests/ folder, and no src/."""
    assert (REPO_PKG_DIR / "tests").is_dir()
    assert not (REPO_PKG_DIR / "src").exists()


def test_c5_uv_lock_includes_lang3s_repo_with_pyyaml():
    """AC5: pnpm uv sync --all-packages --locked succeeds, so uv.lock must already include lang3s-repo."""
    lock = tomllib.loads((BACKEND_DIR / "uv.lock").read_text(encoding="utf-8"))
    assert "lang3s-repo" in lock.get("manifest", {}).get("members", [])
    pkgs = {p["name"]: p for p in lock.get("package", [])}
    assert "lang3s-repo" in pkgs, "uv.lock has no lang3s-repo package"
    deps = [d["name"] for d in pkgs["lang3s-repo"].get("dependencies", [])]
    assert "pyyaml" in deps


@pytest.mark.skipif(shutil.which("pnpm") is None, reason="pnpm is not on PATH")
def test_c5_uv_lock_is_up_to_date():
    """AC5: pnpm uv sync --all-packages --locked succeeds (the lockfile matches every workspace member)."""
    result = subprocess.run(
        ["pnpm", "uv", "lock", "--check", "--offline"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]


def test_c5_agents_md_repo_layout_lists_repo_as_test_only():
    """AC5: the repo layout in AGENTS.md lists packages/repo as test-only."""
    text = AGENTS_MD.read_text(encoding="utf-8")
    m = re.search(r"## Repo layout\s*\n```[^\n]*\n(?P<block>.*?)\n```", text, re.DOTALL)
    assert m, "AGENTS.md has no fenced Repo layout block"
    lines = [line for line in m.group("block").splitlines() if re.match(r"^\s*packages/repo\b", line)]
    assert len(lines) == 1, "the Repo layout block must list packages/repo once"
    assert re.search(r"test[- ]only", lines[0], re.IGNORECASE), lines[0]


def test_command_parser_resolves_frontend_cwd_forms():
    """Guard on the AC7 checks themselves: cd, --dir and working-directory forms all resolve to frontend."""
    step = {"run": "cd frontend && pnpm install --frozen-lockfile\npnpm --dir frontend install --frozen-lockfile"}
    assert step_commands(step) == [
        ("frontend", "pnpm install --frozen-lockfile"),
        ("frontend", "pnpm install --frozen-lockfile"),
    ]
    assert step_commands({"run": "pnpm test", "working-directory": "./frontend/"}) == [("frontend", "pnpm test")]


def test_playwright_parser_distinguishes_install_from_install_deps():
    """Guard on the AC4 checks themselves: install-deps is not mistaken for a browser download."""
    assert playwright_invocation("pnpm exec playwright install --with-deps") == ("install", ["--with-deps"])
    assert playwright_invocation("pnpm exec playwright install-deps") == ("install-deps", [])
    assert playwright_invocation("pnpm test") is None
    assert not _is_browser_download([("install-deps", [])])
    assert _condition("${{ steps.pw.outputs.cache-hit  != 'true' }}") == "steps.pw.outputs.cache-hit != 'true'"
