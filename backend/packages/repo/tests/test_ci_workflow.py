"""Story 002: GitHub runs lint, typecheck, and tests on every pull request push.

These tests load ``.github/workflows/ci.yml`` and the root ``package.json`` and assert each acceptance criterion of
``backlog/002-ci-pr-checks.md``. They fail if the workflow file is missing.
"""

import json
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
REPO_PKG_DIR = BACKEND_DIR / "packages" / "repo"
AGENTS_MD = REPO_ROOT / "AGENTS.md"

# Root package.json scripts as they were when the story was approved. None of them may change.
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

SHA_PINNED_USES = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./-]+)?@[0-9a-f]{40}$")
USES_LINE = re.compile(r"^\s*(?:-\s+)?uses:\s*(?P<ref>[^\s#]+)\s*(?:#\s*(?P<comment>.*\S))?\s*$")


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


def only_job(wf: dict[str, Any]) -> dict[str, Any]:
    jobs = wf.get("jobs")
    assert isinstance(jobs, dict) and len(jobs) == 1, f"expected exactly one job, got {list((jobs or {}).keys())}"
    return next(iter(jobs.values()))


def steps(wf: dict[str, Any]) -> list[dict[str, Any]]:
    job_steps = only_job(wf).get("steps")
    assert isinstance(job_steps, list) and job_steps, "the job has no steps"
    return job_steps


def action_name(step: dict[str, Any]) -> str | None:
    uses = step.get("uses")
    if not isinstance(uses, str):
        return None
    return uses.split("@", 1)[0].lower()


def find_action_steps(wf: dict[str, Any], name: str) -> list[tuple[int, dict[str, Any]]]:
    return [(i, s) for i, s in enumerate(steps(wf)) if action_name(s) == name.lower()]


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


def all_commands(wf: dict[str, Any]) -> list[tuple[int, str, str]]:
    return [(i, cwd, cmd) for i, s in enumerate(steps(wf)) for cwd, cmd in step_commands(s)]


def command_step_indices(wf: dict[str, Any], command: str, cwd: str = ".") -> list[int]:
    return [i for i, c_cwd, cmd in all_commands(wf) if cmd == command and c_cwd == cwd]


def first_install_index(wf: dict[str, Any]) -> int:
    idx = [i for i, _, cmd in all_commands(wf) if cmd.startswith("pnpm install") or cmd.startswith("pnpm uv sync")]
    assert idx, "no install step found"
    return min(idx)


# --------------------------------------------------------------------------------------------------------------------
# Criterion 6: the test loads ci.yml and package.json, and fails if the workflow file is missing.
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
# Criterion 1: triggers, permissions, secrets, concurrency, SHA-pinned actions.
# --------------------------------------------------------------------------------------------------------------------


def test_c1_triggers_only_on_pull_request_to_main(workflow: dict[str, Any]):
    """AC1: triggers only on pull_request events whose base branch is main."""
    on = triggers(workflow)
    assert isinstance(on, dict), f"`on:` must be a mapping restricting pull_request to main, got {on!r}"
    assert set(on.keys()) == {"pull_request"}, f"unexpected triggers: {sorted(map(str, on.keys()))}"
    pr = on["pull_request"]
    assert isinstance(pr, dict), "pull_request must restrict branches to main"
    assert pr.get("branches") == ["main"]
    assert "branches-ignore" not in pr


def test_c1_never_pull_request_target_or_push(workflow: dict[str, Any], workflow_text: str):
    """AC1: never pull_request_target or push."""
    require_workflow()
    on = triggers(workflow)
    keys = set(on.keys()) if isinstance(on, dict) else set(on if isinstance(on, list) else [on])
    assert "pull_request_target" not in keys
    assert "push" not in keys
    assert "pull_request_target" not in workflow_text


def test_c1_top_level_permissions_contents_read(workflow: dict[str, Any]):
    """AC1: sets top-level permissions: contents: read."""
    assert workflow.get("permissions") == {"contents": "read"}


def test_c1_no_job_widens_permissions(workflow: dict[str, Any]):
    """AC1 (security): no job overrides the read-only token with write access."""
    require_workflow()
    for name, job in workflow["jobs"].items():
        perms = job.get("permissions")
        if perms is None:
            continue
        if isinstance(perms, str):
            assert perms not in ("write-all",), f"job {name} grants {perms}"
        else:
            assert "write" not in perms.values(), f"job {name} grants write permissions: {perms}"


def test_c1_references_no_secrets(workflow_text: str):
    """AC1: references no secrets.*"""
    require_workflow()
    assert not re.search(r"\bsecrets\s*(\.|\[)", workflow_text), "workflow references secrets"


def test_c1_concurrency_keyed_on_pr_number_and_cancels_in_progress(workflow: dict[str, Any]):
    """AC1: concurrency group keyed on the pull request number with cancel-in-progress: true."""
    conc = workflow.get("concurrency")
    assert isinstance(conc, dict), "top-level concurrency must be a mapping with group and cancel-in-progress"
    group = conc.get("group")
    assert isinstance(group, str)
    assert re.search(r"github\.event\.pull_request\.number|github\.event\.number", group), group
    assert conc.get("cancel-in-progress") is True


def test_c1_every_uses_is_pinned_to_full_sha_with_tag_comment(workflow: dict[str, Any], workflow_text: str):
    """AC1: every uses: pins a full 40-character commit SHA, with the release tag in a trailing comment."""
    parsed_uses = [s["uses"] for s in steps(workflow) if "uses" in s]
    parsed_uses += [job["uses"] for job in workflow["jobs"].values() if "uses" in job]
    assert parsed_uses, "workflow uses no actions (expected setup-node, pnpm, and uv actions)"

    lines = [m for m in (USES_LINE.match(line) for line in workflow_text.splitlines()) if m]
    assert sorted(m.group("ref") for m in lines) == sorted(parsed_uses), "every uses: must be on its own line"

    for m in lines:
        ref = m.group("ref")
        assert SHA_PINNED_USES.match(ref), f"`{ref}` is not pinned to a full 40-character commit SHA"
        comment = m.group("comment")
        assert comment and re.match(r"^v?\d+(\.\d+)*", comment), f"`{ref}` has no release tag comment: {comment!r}"


def test_c1_sha_regex_rejects_tags_and_short_shas():
    """AC1 (guard on the check itself): tags, branches and short SHAs are not accepted as pins."""
    assert SHA_PINNED_USES.match("actions/checkout@" + "a" * 40)
    assert not SHA_PINNED_USES.match("actions/checkout@v4")
    assert not SHA_PINNED_USES.match("actions/checkout@main")
    assert not SHA_PINNED_USES.match("actions/checkout@" + "a" * 39)
    assert not SHA_PINNED_USES.match("actions/checkout@" + "A" * 40)


# --------------------------------------------------------------------------------------------------------------------
# Criterion 2: one ubuntu-latest job, Node 24, pnpm from packageManager, uv with Python 3.12, locked installs.
# --------------------------------------------------------------------------------------------------------------------


def test_c2_one_job_on_ubuntu_latest(workflow: dict[str, Any]):
    """AC2: one job runs on ubuntu-latest."""
    assert only_job(workflow).get("runs-on") == "ubuntu-latest"


def test_c2_checks_out_the_repo(workflow: dict[str, Any]):
    """AC2: the job checks out the code before setting anything up."""
    found = find_action_steps(workflow, "actions/checkout")
    assert found, "no actions/checkout step"
    assert found[0][0] < first_install_index(workflow)


def test_c2_sets_up_node_24(workflow: dict[str, Any]):
    """AC2: sets up Node 24."""
    found = find_action_steps(workflow, "actions/setup-node")
    assert len(found) == 1, "expected exactly one actions/setup-node step"
    idx, step = found[0]
    version = str((step.get("with") or {}).get("node-version", ""))
    assert re.fullmatch(r"24(\.x)?", version), f"node-version must be 24, got {version!r}"
    assert idx < first_install_index(workflow)


def test_c2_sets_up_pnpm_from_package_manager_field(workflow: dict[str, Any], package_json: dict[str, Any]):
    """AC2: sets up pnpm from the root packageManager field (no hard-coded version in the workflow)."""
    assert package_json["packageManager"].startswith("pnpm@")
    found = find_action_steps(workflow, "pnpm/action-setup")
    corepack = [i for i, _, cmd in all_commands(workflow) if cmd == "corepack enable"]
    assert found or corepack, "pnpm is not set up (pnpm/action-setup or corepack enable)"
    for idx, step in found:
        with_ = step.get("with") or {}
        assert "version" not in with_, "pnpm version must come from packageManager, not the workflow"
        assert idx < first_install_index(workflow)
    for idx in corepack:
        assert idx < first_install_index(workflow)


def test_c2_sets_up_uv_with_python_312(workflow: dict[str, Any]):
    """AC2: sets up uv with Python 3.12."""
    uv_steps = find_action_steps(workflow, "astral-sh/setup-uv")
    assert len(uv_steps) == 1, "expected exactly one astral-sh/setup-uv step"
    python_steps = uv_steps + find_action_steps(workflow, "actions/setup-python")
    versions = [str((s.get("with") or {}).get("python-version", "")) for _, s in python_steps]
    assert "3.12" in versions, f"Python 3.12 is not configured, got {versions}"
    assert all(v in ("", "3.12") for v in versions), f"only Python 3.12 may be configured, got {versions}"
    assert uv_steps[0][0] < first_install_index(workflow)


def test_c2_frozen_lockfile_install_in_repo_root(workflow: dict[str, Any]):
    """AC2: installs with pnpm install --frozen-lockfile in the repo root."""
    assert command_step_indices(workflow, "pnpm install --frozen-lockfile", "."), all_commands(workflow)


def test_c2_frozen_lockfile_install_in_frontend(workflow: dict[str, Any]):
    """AC2: installs with pnpm install --frozen-lockfile in frontend/."""
    assert command_step_indices(workflow, "pnpm install --frozen-lockfile", "frontend"), all_commands(workflow)


def test_c2_no_unfrozen_pnpm_install(workflow: dict[str, Any]):
    """AC2: every pnpm install uses --frozen-lockfile."""
    for _, cwd, cmd in all_commands(workflow):
        if cmd.startswith("pnpm install") or cmd.startswith("pnpm i "):
            assert "--frozen-lockfile" in cmd.split(" "), f"unfrozen install in {cwd}: {cmd}"


def test_c2_uv_sync_all_packages_locked(workflow: dict[str, Any]):
    """AC2: installs with pnpm uv sync --all-packages --locked."""
    matches = [
        (cwd, cmd)
        for _, cwd, cmd in all_commands(workflow)
        if cmd.startswith("pnpm uv sync") and {"--all-packages", "--locked"} <= set(cmd.split(" "))
    ]
    assert matches, all_commands(workflow)
    assert all(cwd == "." for cwd, _ in matches), "pnpm uv sync must run from the repo root"


# --------------------------------------------------------------------------------------------------------------------
# Criterion 3: lint, typecheck, test as separate ordered steps; Playwright --with-deps first; failures fail the job.
# --------------------------------------------------------------------------------------------------------------------


def _single_gate_step(wf: dict[str, Any], command: str) -> int:
    idx = command_step_indices(wf, command, ".")
    assert len(idx) == 1, f"expected `{command}` exactly once from the repo root, found in steps {idx}"
    cmds = [cmd for _, cmd in step_commands(steps(wf)[idx[0]])]
    assert cmds == [command], f"`{command}` must be its own step, but that step runs {cmds}"
    return idx[0]


def test_c3_lint_typecheck_test_are_separate_ordered_steps(workflow: dict[str, Any]):
    """AC3: runs pnpm run lint, then pnpm run typecheck, then pnpm test, as separate steps."""
    lint = _single_gate_step(workflow, "pnpm run lint")
    typecheck = _single_gate_step(workflow, "pnpm run typecheck")
    test = _single_gate_step(workflow, "pnpm test")
    assert lint < typecheck < test


def test_c3_gates_run_after_installs(workflow: dict[str, Any]):
    """AC3: the gate steps run after every install step."""
    installs = [
        i for i, _, cmd in all_commands(workflow) if cmd.startswith("pnpm install") or cmd.startswith("pnpm uv sync")
    ]
    lint = _single_gate_step(workflow, "pnpm run lint")
    assert installs and max(installs) < lint


def test_c3_playwright_browsers_installed_with_deps_before_tests(workflow: dict[str, Any]):
    """AC3: Playwright browsers are installed with --with-deps before pnpm test."""
    pw = [i for i, _, cmd in all_commands(workflow) if "playwright install" in cmd and "--with-deps" in cmd.split(" ")]
    assert pw, "no `playwright install --with-deps` step"
    assert min(pw) < _single_gate_step(workflow, "pnpm test")


def test_c3_no_step_or_job_continues_on_error(workflow: dict[str, Any]):
    """AC3: any step that exits non-zero fails the job (no continue-on-error)."""
    job = only_job(workflow)
    assert "continue-on-error" not in job or job["continue-on-error"] is False
    for step in steps(workflow):
        assert "continue-on-error" not in step or step["continue-on-error"] is False, step


def test_c3_no_commands_swallow_failures(workflow: dict[str, Any]):
    """AC3: no run step masks a non-zero exit (|| true, || exit 0, set +e)."""
    for step in steps(workflow):
        run = step.get("run")
        if not isinstance(run, str):
            continue
        assert not re.search(r"\|\|\s*(true|:|exit\s+0)\b|\|\|\s*:\s*$", run, re.MULTILINE), run
        assert not re.search(r"\bset\s+\+e\b", run), run


# --------------------------------------------------------------------------------------------------------------------
# Criterion 4: root typecheck script, exits 0, no existing script changes.
# --------------------------------------------------------------------------------------------------------------------


def test_c4_root_typecheck_script_runs_backend_then_frontend(package_json: dict[str, Any]):
    """AC4: typecheck runs pnpm --filter @lang3s/backend typecheck and then pnpm --filter @lang3s/frontend check."""
    script = package_json["scripts"].get("typecheck")
    assert isinstance(script, str), "root package.json has no typecheck script"
    parts = [" ".join(p.split()) for p in script.split("&&")]
    assert parts == ["pnpm --filter @lang3s/backend typecheck", "pnpm --filter @lang3s/frontend check"]


def test_c4_no_existing_root_script_changes(package_json: dict[str, Any]):
    """AC4: no existing script changes; typecheck is the only addition."""
    scripts = dict(package_json["scripts"])
    assert "typecheck" in scripts, "root package.json has no typecheck script"
    scripts.pop("typecheck")
    assert scripts == EXISTING_ROOT_SCRIPTS


@pytest.mark.skipif(shutil.which("pnpm") is None, reason="pnpm is not on PATH")
def test_c4_root_typecheck_exits_zero(package_json: dict[str, Any]):
    """AC4: on main, pnpm run typecheck exits 0."""
    assert "typecheck" in package_json["scripts"], "root package.json has no typecheck script"
    result = subprocess.run(
        ["pnpm", "run", "typecheck"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=600, check=False
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5: backend/packages/repo is a test-only uv workspace member.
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


@pytest.mark.skipif(shutil.which("pnpm") is None, reason="pnpm is not on PATH")
def test_c5_check_deps_succeeds():
    """AC5: pnpm run check-deps succeeds with the new workspace member."""
    assert (REPO_PKG_DIR / "pyproject.toml").is_file(), "lang3s-repo is not a workspace member yet"
    result = subprocess.run(
        ["pnpm", "run", "check-deps"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=600, check=False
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
    """Guard on the AC2 check itself: cd, --dir and working-directory forms all resolve to frontend."""
    step = {"run": "cd frontend && pnpm install --frozen-lockfile\npnpm --dir frontend install --frozen-lockfile"}
    assert step_commands(step) == [
        ("frontend", "pnpm install --frozen-lockfile"),
        ("frontend", "pnpm install --frozen-lockfile"),
    ]
    assert step_commands({"run": "pnpm test", "working-directory": "./frontend/"}) == [("frontend", "pnpm test")]
