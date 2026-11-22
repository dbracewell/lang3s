"""CI skips its heavy steps when a pull request changes only ``backlog/``.

Story approvals and done-markers touch only ``backlog/``. The workflow's "Detect story-only changes"
step decides whether everything after it runs. These tests run that step's real script against
merge commits built in temporary git repos, with the same shell flags GitHub Actions uses.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
GATE = "steps.changes.outputs.code == 'true'"


@pytest.fixture(scope="module")
def job_steps() -> list[dict[str, Any]]:
    workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    (job,) = workflow["jobs"].values()
    return job["steps"]


@pytest.fixture(scope="module")
def detect_index(job_steps: list[dict[str, Any]]) -> int:
    ids = [i for i, s in enumerate(job_steps) if s.get("id") == "changes"]
    assert len(ids) == 1, "expected exactly one step with id `changes`"
    return ids[0]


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


def _run_detect(job_steps: list[dict[str, Any]], detect_index: int, repo: Path) -> str:
    output = repo.parent / "github_output"
    output.write_text("")
    script = repo.parent / "detect.sh"
    script.write_text(job_steps[detect_index]["run"])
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
    tmp_path: Path, job_steps: list[dict[str, Any]], detect_index: int, changed: list[str], expected: str
):
    repo = _merge_commit_repo(tmp_path, changed)
    assert _run_detect(job_steps, detect_index, repo) == expected


def test_checkout_fetches_merge_parents_and_precedes_detection(job_steps: list[dict[str, Any]], detect_index: int):
    assert detect_index == 1, "detection must run right after checkout, before any setup"
    checkout = job_steps[0]
    assert str(checkout.get("uses", "")).startswith("actions/checkout@")
    assert checkout.get("with", {}).get("fetch-depth") == 2
    assert "if" not in checkout


def test_every_step_after_detection_is_gated(job_steps: list[dict[str, Any]], detect_index: int):
    after = job_steps[detect_index + 1 :]
    assert after, "no steps after detection"
    ungated = [s.get("name") for s in after if s.get("if") != GATE]
    assert not ungated, f"steps that would run on a backlog-only PR: {ungated}"


def test_job_itself_is_not_conditional():
    """Gating is per step, so the single job always runs and reports a result for the required check."""
    workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    (job,) = workflow["jobs"].values()
    assert "if" not in job
