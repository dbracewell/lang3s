"""Story 004-stream-system-key, criteria 5 and 6, as amended by story 006-unified-env-file, criterion 1.

Criterion 5 (story 004): ``.env.example`` documents ``SYSTEM_KEY``, and ``mprocs.yaml`` lists ``SYSTEM_KEY: null``
under the frontend's ``env``. Story 006 replaces ``backend/.env.example`` with one repo-root ``.env.example`` that
both apps read, so it now has exactly one active ``SYSTEM_KEY=""`` line, with a comment saying both apps read it.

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
ROOT_ENV_EXAMPLE = REPO_ROOT / ".env.example"
BACKEND_ENV_EXAMPLE = REPO_ROOT / "backend" / ".env.example"
MPROCS_PATH = REPO_ROOT / "mprocs.yaml"
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"

ACTIVE_ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?SYSTEM_KEY\s*=")
COMMENTED_ASSIGNMENT = re.compile(r"^\s*#\s*SYSTEM_KEY\s*=")
COMMENT = re.compile(r"^\s*#")


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5 (story 004) / criterion 1 (story 006): the root .env.example and mprocs.yaml
# --------------------------------------------------------------------------------------------------------------------


def _root_env_lines() -> list[str]:
    return ROOT_ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()


def _system_key_comment_block(lines: list[str]) -> str:
    """The contiguous ``#`` lines directly above the single active ``SYSTEM_KEY=`` line."""
    indices = [i for i, line in enumerate(lines) if ACTIVE_ASSIGNMENT.match(line)]
    assert len(indices) == 1, f"expected exactly one active `SYSTEM_KEY=` line, found {len(indices)}"
    start = indices[0]
    while start > 0 and COMMENT.match(lines[start - 1]):
        start -= 1
    return "\n".join(lines[start : indices[0]])


def test_s006_c1_backend_env_example_is_deleted():
    """story 006 criterion 1: backend/.env.example is replaced by the root .env.example."""
    assert not BACKEND_ENV_EXAMPLE.exists(), "backend/.env.example should be deleted"


def test_s006_c1_root_env_example_assigns_system_key_once_with_an_empty_value():
    """story 006 criterion 1: `SYSTEM_KEY=""` appears exactly once, as an active assignment with an empty value."""
    active = [line for line in _root_env_lines() if ACTIVE_ASSIGNMENT.match(line)]
    assert active == ['SYSTEM_KEY=""'], f'expected one `SYSTEM_KEY=""` line, found {active}'


def test_s006_c1_root_env_example_has_no_commented_out_system_key_line():
    """story 006 criterion 1: SYSTEM_KEY appears once, so there is no leftover `# SYSTEM_KEY=` line."""
    commented = [line for line in _root_env_lines() if COMMENTED_ASSIGNMENT.match(line)]
    assert commented == [], f"unexpected commented-out SYSTEM_KEY line(s): {commented}"


def test_s006_c1_system_key_comment_says_both_apps_read_it():
    """story 006 criterion 1: the comment above SYSTEM_KEY says both apps (frontend and backend) read it."""
    block = _system_key_comment_block(_root_env_lines())
    lowered = block.lower()
    assert block.strip(), "no comment directly above `SYSTEM_KEY=`"
    assert re.search(r"\bboth\b", lowered), f"SYSTEM_KEY comment does not say both apps read it: {block!r}"
    assert "frontend" in lowered, f"SYSTEM_KEY comment does not mention the frontend: {block!r}"
    assert "backend" in lowered, f"SYSTEM_KEY comment does not mention the backend: {block!r}"
    assert re.search(r"\bread", lowered), f"SYSTEM_KEY comment does not say the apps read it: {block!r}"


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
    # Only the Test job generates the throwaway auth values (story 019).
    return workflow["jobs"]["test"]["steps"]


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
