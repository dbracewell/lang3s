"""CI skips its heavy steps when a pull request changes only ``backlog/`` (stories 002 and 019).

Story approvals and done-markers touch only ``backlog/``. Each of the three parallel jobs from story 019 (Lint,
Typecheck, and Test) has a "Detect story-only changes" step that decides whether everything after it runs, so each job
still reports success on a backlog-only pull request. These tests run every job's real detection script against merge
commits built in temporary git repos, with the same shell flags GitHub Actions uses. They also check that the only
job-level condition is the one that skips draft pull requests (story 019 AC6).
"""

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
JOB_KEYS = ("lint", "typecheck", "test")
GATE = "steps.changes.outputs.code == 'true'"
# A later step may AND the gate with a cache-hit check (the Test job's Playwright cache), but the gate must be there.
GATE_WITH_CACHE_HIT = re.compile(
    r"^" + re.escape(GATE) + r" && steps\.[A-Za-z0-9_-]+\.outputs\.cache-hit [!=]= 'true'$",
)
DRAFT_SKIPS = {"github.event.pull_request.draft == false", "!github.event.pull_request.draft"}


# Never raises: an exception in a fixture is reported as an ERROR, not a FAILED test.
@pytest.fixture(scope="module")
def workflow() -> dict[str, Any]:
    if not WORKFLOW_PATH.is_file():
        return {}
    data = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def jobs(wf: dict[str, Any]) -> dict[str, dict[str, Any]]:
    found = wf.get("jobs")
    assert isinstance(found, dict) and found, f"the workflow defines no jobs: {WORKFLOW_PATH}"
    return found


def job(wf: dict[str, Any], key: str) -> dict[str, Any]:
    found = jobs(wf)
    assert key in found, f"no `{key}` job; the workflow's jobs are {sorted(found)}"
    return found[key]


def job_steps(wf: dict[str, Any], key: str) -> list[dict[str, Any]]:
    found = job(wf, key).get("steps")
    assert isinstance(found, list) and found, f"job `{key}` has no steps"
    return found


def detect_index(steps: list[dict[str, Any]]) -> int:
    ids = [i for i, s in enumerate(steps) if s.get("id") == "changes"]
    assert len(ids) == 1, "expected exactly one step with id `changes`"
    return ids[0]


def _condition(value: Any) -> str:
    """Normalize an `if:` value: collapse whitespace and drop an optional ${{ }} wrapper."""
    text = " ".join(str(value).split())
    if text.startswith("${{") and text.endswith("}}"):
        text = text[3:-2].strip()
    return text


def is_gated(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    cond = _condition(value)
    return cond == GATE or bool(GATE_WITH_CACHE_HIT.match(cond))


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=ci", "-c", "user.email=ci@example.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def _merge_commit_repo(tmp_path: Path, changed: list[str]) -> Path:
    """A repo whose HEAD is a --no-ff merge of a branch that changes `changed`, like a PR merge ref."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("base\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "checkout", "-q", "-b", "pr")
    for rel in changed:
        f = repo / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("change\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "pr")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "pr")
    return repo


def _run_detect(steps: list[dict[str, Any]], repo: Path) -> str:
    output = repo.parent / "github_output"
    output.write_text("")
    script = repo.parent / "detect.sh"
    script.write_text(steps[detect_index(steps)]["run"])
    subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        cwd=repo,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "GITHUB_OUTPUT": str(output)},
        check=True,
        capture_output=True,
    )
    lines = [ln for ln in output.read_text().splitlines() if ln.startswith("code=")]
    assert len(lines) == 1, f"expected one code= output, got {lines}"
    return lines[0].removeprefix("code=")


@pytest.mark.parametrize("key", JOB_KEYS)
@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        (["backlog/003-x.md"], "false"),
        (["backlog/003-x.md", "backlog/004-y.md"], "false"),
        (["backlog/003-x.md", "frontend/src/app.ts"], "true"),
        (["scripts/run-story.sh"], "true"),
        (["handoff/003-x.md"], "true"),
        (["backlog-notes.md"], "true"),
        (["docs/backlog/x.md"], "true"),
        # Over 64 KB of paths, more than a pipe buffer holds, so a `printf | grep -q` version of the
        # check would hit SIGPIPE under pipefail and wrongly skip CI.
        ([f"backend/packages/services/src/lang3s/services/domain/gen/mod_{i:05d}.py" for i in range(1500)], "true"),
    ],
    ids=[
        "one-story",
        "two-stories",
        "story-and-code",
        "scripts-only",
        "handoff-only",
        "root-file-named-backlog",
        "nested-backlog-dir",
        "many-code-files",
    ],
)
def test_detect_step_runs_ci_unless_only_backlog_changed(
    tmp_path: Path, workflow: dict[str, Any], key: str, changed: list[str], expected: str
):
    """019 AC2: each job's real detection script skips CI only when every changed file is under backlog/."""
    steps = job_steps(workflow, key)
    repo = _merge_commit_repo(tmp_path, changed)
    assert _run_detect(steps, repo) == expected


@pytest.mark.parametrize("key", JOB_KEYS)
def test_checkout_fetches_merge_parents_and_precedes_detection(workflow: dict[str, Any], key: str):
    """019 AC2: in every job, step 0 is an unconditional checkout with fetch-depth 2 and step 1 is detection."""
    steps = job_steps(workflow, key)
    assert detect_index(steps) == 1, "detection must run right after checkout, before any setup"
    checkout = steps[0]
    assert str(checkout.get("uses", "")).startswith("actions/checkout@")
    assert checkout.get("with", {}).get("fetch-depth") == 2
    assert "if" not in checkout
    assert "if" not in steps[1], "the detection step itself must always run"


@pytest.mark.parametrize("key", JOB_KEYS)
def test_every_step_after_detection_is_gated(workflow: dict[str, Any], key: str):
    """019 AC2: every step after detection in every job is gated on steps.changes.outputs.code == 'true'."""
    steps = job_steps(workflow, key)
    after = steps[detect_index(steps) + 1 :]
    assert after, "no steps after detection"
    ungated = [s.get("name") for s in after if not is_gated(s.get("if"))]
    assert not ungated, f"steps in job `{key}` that would run on a backlog-only PR: {ungated}"


def test_detection_script_is_identical_in_every_job(workflow: dict[str, Any]):
    """019 AC2: the three jobs use the same detection script, so they agree on whether to skip."""
    scripts = {}
    for key in JOB_KEYS:
        steps = job_steps(workflow, key)
        scripts[key] = steps[detect_index(steps)].get("run")
    assert len(set(scripts.values())) == 1, f"detection scripts differ between jobs: {sorted(scripts)}"


@pytest.mark.parametrize("key", JOB_KEYS)
def test_job_condition_only_skips_drafts(workflow: dict[str, Any], key: str):
    """019 AC6: each job's only condition skips draft pull requests. Other gating is per step, so a backlog-only
    non-draft PR still runs the job and reports success for the required check."""
    j = job(workflow, key)
    assert "if" in j, f"job `{key}` has no `if:` to skip draft pull requests"
    assert _condition(j["if"]) in DRAFT_SKIPS, f"job `{key}` condition must only skip drafts, got {j['if']!r}"


def test_gate_matcher_accepts_plain_and_cache_hit_forms():
    """Guard on the AC2 check itself: the plain gate and gate && cache-hit pass; a bare cache-hit check does not."""
    assert is_gated(GATE)
    assert is_gated("${{ " + GATE + " }}")
    assert is_gated(GATE + " && steps.pw-cache.outputs.cache-hit != 'true'")
    assert not is_gated("steps.pw-cache.outputs.cache-hit != 'true'")
    assert not is_gated(GATE + " || always()")
    assert not is_gated(None)
