"""Workflow security guards and Playwright lockfile version script tests."""

import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
RELEASE_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "release.yml"
FRONTEND_LOCKFILE = REPO_ROOT / "frontend" / "pnpm-lock.yaml"

PLAYWRIGHT_CACHE_PATH = "~/.cache/ms-playwright"
SHA_PINNED_USES = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./-]+)?@[0-9a-f]{40}$")
USES_LINE = re.compile(r"^\s*(?:-\s+)?uses:\s*(?P<ref>[^\s#]+)\s*(?:#\s*(?P<comment>.*\S))?\s*$")
STEP_OUTPUT_REF = re.compile(r"steps\.(?P<id>[A-Za-z0-9_-]+)\.outputs\.(?P<name>[A-Za-z0-9_-]+)")
LOCKFILE_PLAYWRIGHT_KEY = re.compile(r"^\s+'?playwright@(?P<version>\d+\.\d+\.\d+)'?:", re.MULTILINE)


# For the guards that hold for every workflow. The other tests are about ci.yml only.
every_workflow = pytest.mark.parametrize(
    "workflow_path", [WORKFLOW_PATH, RELEASE_WORKFLOW_PATH], ids=lambda path: path.name
)


@pytest.fixture
def workflow_path() -> Path:
    return WORKFLOW_PATH


@pytest.fixture
def workflow_text(workflow_path: Path) -> str:
    if not workflow_path.is_file():
        pytest.fail(f"workflow file is missing: {workflow_path}")
    return workflow_path.read_text(encoding="utf-8")


@pytest.fixture
def workflow(workflow_path: Path, workflow_text: str) -> dict[str, Any]:
    data = yaml.safe_load(workflow_text)
    assert isinstance(data, dict), f"workflow is not a YAML mapping: {workflow_path}"
    return data


def _triggers(wf: dict[str, Any]) -> Any:
    return wf["on"] if "on" in wf else wf.get(True)


def _jobs(wf: dict[str, Any]) -> dict[str, dict[str, Any]]:
    found = wf.get("jobs")
    assert isinstance(found, dict) and found, "the workflow defines no jobs"
    return found


def _all_steps(wf: dict[str, Any]) -> list[tuple[str, int, dict[str, Any]]]:
    return [(key, i, s) for key, j in _jobs(wf).items() for i, s in enumerate(j.get("steps") or [])]


def _action_name(step: dict[str, Any]) -> str | None:
    uses = step.get("uses")
    return uses.split("@", 1)[0].lower() if isinstance(uses, str) else None


def _normalize_dir(d: str) -> str:
    d = d.strip().strip("'\"")
    if d.startswith("./"):
        d = d[2:]
    return d.rstrip("/") or "."


def _step_commands(step: dict[str, Any]) -> list[str]:
    run = step.get("run")
    if not isinstance(run, str):
        return []
    out: list[str] = []
    for line in run.splitlines():
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        for part in re.split(r"&&|;", line):
            cmd = " ".join(part.split())
            if cmd:
                out.append(cmd)
    return out


def _playwright_version_step(wf: dict[str, Any]) -> tuple[dict[str, Any], str]:
    steps = _jobs(wf)["test"]["steps"]
    cache_matches = [
        (i, s)
        for i, s in enumerate(steps)
        if _action_name(s) == "actions/cache"
        and PLAYWRIGHT_CACHE_PATH in str((s.get("with") or {}).get("path", "")).splitlines()
    ]
    assert len(cache_matches) == 1, f"expected one actions/cache step caching {PLAYWRIGHT_CACHE_PATH}"
    cache_idx, cache = cache_matches[0]
    key = str((cache.get("with") or {}).get("key", ""))
    for m in STEP_OUTPUT_REF.finditer(key):
        for s in steps[:cache_idx]:
            if s.get("id") == m.group("id") and "pnpm-lock.yaml" in str(s.get("run", "")):
                return s, m.group("name")
    pytest.fail(f"Playwright cache key {key!r} uses no output of an earlier step reading pnpm-lock.yaml")


def _lockfile_playwright_version(text: str) -> str:
    versions = set(LOCKFILE_PLAYWRIGHT_KEY.findall(text))
    assert len(versions) == 1, f"expected one playwright@<version> key in lockfile, got {sorted(versions)}"
    return versions.pop()


def _exec_version_step(step: dict[str, Any], root: Path, work: Path) -> tuple[subprocess.CompletedProcess[str], str]:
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


def _run_version_step(step: dict[str, Any], root: Path, output_name: str, work: Path) -> str:
    result, written = _exec_version_step(step, root, work)
    assert result.returncode == 0, f"version step failed ({result.returncode}): {result.stderr[-2000:]}"
    lines = [ln for ln in written.splitlines() if ln.startswith(f"{output_name}=")]
    assert len(lines) == 1, f"expected one {output_name}= output, got {written!r}"
    return lines[0].removeprefix(f"{output_name}=").strip()


def _fake_checkout(tmp_path: Path, lockfile: str) -> Path:
    root = tmp_path / "checkout"
    (root / "frontend").mkdir(parents=True)
    (root / "frontend" / "pnpm-lock.yaml").write_text(lockfile, encoding="utf-8")
    return root


# --------------------------------------------------------------------------------------------------------------------
# CI security guards
# --------------------------------------------------------------------------------------------------------------------


def test_triggers_only_on_pull_request_to_main(workflow: dict[str, Any], workflow_text: str):
    on = _triggers(workflow)
    assert isinstance(on, dict) and set(on.keys()) == {"pull_request"}
    pr = on["pull_request"]
    assert isinstance(pr, dict) and pr.get("branches") == ["main"]
    assert "branches-ignore" not in pr
    assert "pull_request_target" not in workflow_text


def test_permissions_are_read_only_and_no_job_widens_them(workflow: dict[str, Any]):
    assert workflow.get("permissions") == {"contents": "read"}
    for name, j in _jobs(workflow).items():
        perms = j.get("permissions")
        if perms is None:
            continue
        if isinstance(perms, str):
            assert perms != "write-all", f"job {name} grants {perms}"
        else:
            assert "write" not in perms.values(), f"job {name} grants write permissions: {perms}"


def test_references_no_secrets(workflow_text: str):
    assert not re.search(r"\bsecrets\s*(\.|\[)", workflow_text), "workflow references secrets"


@every_workflow
def test_every_uses_is_pinned_to_full_sha_with_tag_comment(workflow: dict[str, Any], workflow_text: str):
    parsed_uses = [s["uses"] for _, _, s in _all_steps(workflow) if "uses" in s]
    parsed_uses += [j["uses"] for j in _jobs(workflow).values() if "uses" in j]
    assert parsed_uses

    lines = [m for m in (USES_LINE.match(line) for line in workflow_text.splitlines()) if m]
    assert sorted(m.group("ref") for m in lines) == sorted(parsed_uses)

    for m in lines:
        ref = m.group("ref")
        assert SHA_PINNED_USES.match(ref), f"`{ref}` is not pinned to a full 40-character commit SHA"
        comment = m.group("comment")
        assert comment and re.match(r"^v?\d+(\.\d+)*", comment), f"`{ref}` has no release tag comment: {comment!r}"


@every_workflow
def test_every_checkout_does_not_persist_credentials(workflow: dict[str, Any]):
    for key, j in _jobs(workflow).items():
        checkouts = [s for s in j.get("steps") or [] if _action_name(s) == "actions/checkout"]
        assert checkouts, f"no actions/checkout step in job `{key}`"
        for step in checkouts:
            value = (step.get("with") or {}).get("persist-credentials")
            assert value is False or value == "false", f"job `{key}` checkout must set persist-credentials: false"


@every_workflow
def test_no_unfrozen_pnpm_install(workflow: dict[str, Any]):
    for key, _, step in _all_steps(workflow):
        for cmd in _step_commands(step):
            if cmd.startswith("pnpm install") or cmd.startswith("pnpm i "):
                assert "--frozen-lockfile" in cmd.split(" "), f"unfrozen install in job `{key}`: {cmd}"


@every_workflow
def test_no_step_or_job_swallows_failures(workflow: dict[str, Any]):
    for name, j in _jobs(workflow).items():
        assert j.get("continue-on-error") in (None, False), f"job {name}"
    for key, _, step in _all_steps(workflow):
        assert step.get("continue-on-error") in (None, False), (key, step)
        run = step.get("run")
        if isinstance(run, str):
            assert not re.search(r"\|\|\s*(true|:|exit\s+0)\b|\|\|\s*:\s*$", run, re.MULTILINE), (key, run)
            assert not re.search(r"\bset\s+\+e\b", run), (key, run)


# --------------------------------------------------------------------------------------------------------------------
# Playwright lockfile version script tests
# --------------------------------------------------------------------------------------------------------------------


def test_version_step_outputs_the_real_lockfile_playwright_version(workflow: dict[str, Any], tmp_path: Path):
    step, output_name = _playwright_version_step(workflow)
    expected = _lockfile_playwright_version(FRONTEND_LOCKFILE.read_text(encoding="utf-8"))
    value = _run_version_step(step, REPO_ROOT, output_name, tmp_path / "work")
    assert value in (expected, f"playwright@{expected}")


def test_version_step_reads_the_lockfile_not_a_hardcoded_version(workflow: dict[str, Any], tmp_path: Path):
    step, output_name = _playwright_version_step(workflow)
    root = _fake_checkout(
        tmp_path,
        "lockfileVersion: '9.0'\n\n"
        "packages:\n\n"
        "  '@playwright/test@9.7.1':\n    resolution: {integrity: sha512-a}\n\n"
        "  playwright-core@1.2.3:\n    resolution: {integrity: sha512-b}\n\n"
        "  playwright@9.8.7:\n    resolution: {integrity: sha512-c}\n",
    )
    value = _run_version_step(step, root, output_name, tmp_path / "work")
    assert value in ("9.8.7", "playwright@9.8.7")


def test_version_step_fails_without_a_playwright_key(workflow: dict[str, Any], tmp_path: Path):
    step, output_name = _playwright_version_step(workflow)
    root = _fake_checkout(
        tmp_path,
        "lockfileVersion: '9.0'\n\n"
        "packages:\n\n"
        "  '@playwright/test@9.7.1':\n    resolution: {integrity: sha512-a}\n\n"
        "  playwright-core@1.2.3:\n    resolution: {integrity: sha512-b}\n",
    )
    result, written = _exec_version_step(step, root, tmp_path / "work")
    assert result.returncode != 0
    values = [
        ln.removeprefix(f"{output_name}=").strip() for ln in written.splitlines() if ln.startswith(f"{output_name}=")
    ]
    assert not any(values)


def test_version_step_reads_a_quoted_playwright_key(workflow: dict[str, Any], tmp_path: Path):
    step, output_name = _playwright_version_step(workflow)
    root = _fake_checkout(
        tmp_path,
        "lockfileVersion: '9.0'\n\n"
        "packages:\n\n"
        "  '@playwright/test@9.7.1':\n    resolution: {integrity: sha512-a}\n\n"
        "  'playwright-core@1.2.3':\n    resolution: {integrity: sha512-b}\n\n"
        "  'playwright@9.8.7':\n    resolution: {integrity: sha512-c}\n",
    )
    value = _run_version_step(step, root, output_name, tmp_path / "work")
    assert value in ("9.8.7", "playwright@9.8.7")
