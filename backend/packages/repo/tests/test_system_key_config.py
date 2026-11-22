"""Story 004-stream-system-key, criteria 5 and 6.

Criterion 5: ``backend/.env.example`` documents ``SYSTEM_KEY`` as a commented-out line that says it must match the
frontend's ``SYSTEM_KEY``, and ``mprocs.yaml`` lists ``SYSTEM_KEY: null`` under the frontend's ``env``.

Criterion 6: the CI workflow's throwaway-values step also generates and masks a random ``SYSTEM_KEY``. The step's real
script is run here with the shell flags GitHub Actions uses, against a temporary ``GITHUB_ENV`` file.
"""

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

# tests -> repo -> packages -> backend -> repo root
REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_ENV_EXAMPLE = REPO_ROOT / "backend" / ".env.example"
MPROCS_PATH = REPO_ROOT / "mprocs.yaml"
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"

ACTIVE_ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?SYSTEM_KEY\s*=")
COMMENTED_ASSIGNMENT = re.compile(r"^\s*#\s*SYSTEM_KEY\s*=")
COMMENT = re.compile(r"^\s*#")


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5: backend/.env.example and mprocs.yaml
# --------------------------------------------------------------------------------------------------------------------


def _backend_env_lines() -> list[str]:
    return BACKEND_ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()


def _system_key_comment_block(lines: list[str]) -> str:
    """The commented-out ``# SYSTEM_KEY=`` line plus the contiguous ``#`` lines directly above it."""
    indices = [i for i, line in enumerate(lines) if COMMENTED_ASSIGNMENT.match(line)]
    assert len(indices) == 1, f"expected exactly one commented-out `# SYSTEM_KEY=` line, found {len(indices)}"
    start = indices[0]
    while start > 0 and COMMENT.match(lines[start - 1]):
        start -= 1
    return "\n".join(lines[start : indices[0] + 1])


def test_c5_backend_env_example_has_a_commented_out_system_key_line():
    """criterion 5: backend/.env.example documents SYSTEM_KEY as a commented-out line."""
    lines = _backend_env_lines()
    assert any(COMMENTED_ASSIGNMENT.match(line) for line in lines), "no `# SYSTEM_KEY=` line"


def test_c5_backend_env_example_does_not_assign_system_key():
    """criterion 5: SYSTEM_KEY is commented out, never an active assignment (no shared default secret)."""
    active = [line for line in _backend_env_lines() if ACTIVE_ASSIGNMENT.match(line)]
    assert active == [], f"SYSTEM_KEY must be commented out, found active assignment(s): {active}"


def test_c5_backend_env_example_says_system_key_must_match_the_frontend():
    """criterion 5: the SYSTEM_KEY comment says it must match the frontend's SYSTEM_KEY."""
    block = _system_key_comment_block(_backend_env_lines())
    lowered = block.lower()
    assert "must match" in lowered, f"SYSTEM_KEY comment does not say it must match: {block!r}"
    assert "frontend" in lowered, f"SYSTEM_KEY comment does not mention the frontend: {block!r}"
    # The block names SYSTEM_KEY in its prose, not only in the `# SYSTEM_KEY=` line itself.
    assert block.count("SYSTEM_KEY") >= 2, f"SYSTEM_KEY comment does not name the frontend's SYSTEM_KEY: {block!r}"


@pytest.fixture(scope="module")
def mprocs() -> dict[str, Any]:
    data = yaml.safe_load(MPROCS_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_c5_mprocs_lists_system_key_null_under_frontend_env(mprocs: dict[str, Any]):
    """criterion 5: mprocs.yaml lists `SYSTEM_KEY: null` under the frontend's env."""
    env = mprocs["procs"]["frontend"]["env"]
    assert "SYSTEM_KEY" in env, f"frontend env keys: {sorted(env)}"
    assert env["SYSTEM_KEY"] is None


def test_c5_mprocs_keeps_admin_passphrase_for_install(mprocs: dict[str, Any]):
    """criterion 5 (guard): SYSTEM_KEY is added alongside ADMIN_PASSPHRASE, which /install still needs."""
    env = mprocs["procs"]["frontend"]["env"]
    assert "ADMIN_PASSPHRASE" in env
    assert env["ADMIN_PASSPHRASE"] is None


# --------------------------------------------------------------------------------------------------------------------
# Criterion 6: the CI throwaway-values step generates and masks a random SYSTEM_KEY
# --------------------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def job_steps() -> list[dict[str, Any]]:
    workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    (job,) = workflow["jobs"].values()
    return job["steps"]


def _throwaway_index(job_steps: list[dict[str, Any]]) -> int:
    matches = [
        i
        for i, s in enumerate(job_steps)
        if isinstance(s.get("run"), str) and "GITHUB_ENV" in s["run"] and "BETTER_AUTH_SECRET" in s["run"]
    ]
    assert len(matches) == 1, f"expected one throwaway-values step writing to $GITHUB_ENV, found {len(matches)}"
    return matches[0]


def _run_throwaway(job_steps: list[dict[str, Any]], tmp_path: Path) -> tuple[dict[str, str], str]:
    """Run the step's script. Returns (values written to GITHUB_ENV, stdout)."""
    github_env = tmp_path / "github_env"
    github_env.write_text("")
    script = tmp_path / "throwaway.sh"
    script.write_text(job_steps[_throwaway_index(job_steps)]["run"])
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "GITHUB_ENV": str(github_env)},
        check=True,
        capture_output=True,
        text=True,
    )
    values: dict[str, str] = {}
    for line in github_env.read_text().splitlines():
        name, sep, value = line.partition("=")
        if sep:
            assert name not in values, f"{name} written to GITHUB_ENV more than once"
            values[name] = value
    return values, result.stdout


def test_c6_throwaway_step_writes_a_non_empty_system_key(job_steps: list[dict[str, Any]], tmp_path: Path):
    """criterion 6: the throwaway-values step also generates a SYSTEM_KEY."""
    values, _ = _run_throwaway(job_steps, tmp_path)
    assert "SYSTEM_KEY" in values, f"GITHUB_ENV keys: {sorted(values)}"
    assert len(values["SYSTEM_KEY"]) >= 32, "SYSTEM_KEY should be a high-entropy value"
    assert re.fullmatch(r"[0-9a-f]+", values["SYSTEM_KEY"]), "SYSTEM_KEY should be openssl-generated hex"


def test_c6_throwaway_system_key_is_random_per_run(job_steps: list[dict[str, Any]], tmp_path: Path):
    """criterion 6: SYSTEM_KEY is random, so two runs produce different values."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first, _ = _run_throwaway(job_steps, tmp_path / "a")
    second, _ = _run_throwaway(job_steps, tmp_path / "b")
    assert first.get("SYSTEM_KEY") and second.get("SYSTEM_KEY")
    assert first["SYSTEM_KEY"] != second["SYSTEM_KEY"]


def test_c6_throwaway_system_key_differs_from_admin_passphrase(job_steps: list[dict[str, Any]], tmp_path: Path):
    """criterion 6 (with criterion 1): SYSTEM_KEY and ADMIN_PASSPHRASE are separate secrets in CI."""
    values, _ = _run_throwaway(job_steps, tmp_path)
    assert values.get("SYSTEM_KEY")
    assert values.get("ADMIN_PASSPHRASE")
    assert values["SYSTEM_KEY"] != values["ADMIN_PASSPHRASE"]
    assert values["SYSTEM_KEY"] != values.get("BETTER_AUTH_SECRET")


def test_c6_throwaway_step_masks_the_system_key(job_steps: list[dict[str, Any]], tmp_path: Path):
    """criterion 6: the generated SYSTEM_KEY is masked with ::add-mask:: in the log."""
    values, stdout = _run_throwaway(job_steps, tmp_path)
    assert values.get("SYSTEM_KEY"), "no SYSTEM_KEY written to GITHUB_ENV"
    masks = [line.removeprefix("::add-mask::") for line in stdout.splitlines() if line.startswith("::add-mask::")]
    assert values["SYSTEM_KEY"] in masks, "SYSTEM_KEY is not masked"


def test_c6_throwaway_step_runs_before_the_test_step(job_steps: list[dict[str, Any]]):
    """criterion 6: SYSTEM_KEY is in the environment when `pnpm test` runs, and the Test step does not blank it."""
    test_indices = [i for i, s in enumerate(job_steps) if s.get("run") == "pnpm test"]
    assert len(test_indices) == 1
    assert _throwaway_index(job_steps) < test_indices[0]
    test_env = job_steps[test_indices[0]].get("env") or {}
    assert "SYSTEM_KEY" not in test_env, "the Test step must not override the generated SYSTEM_KEY"
