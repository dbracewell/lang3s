"""Behavioral tests for the CI throwaway-secret generation step."""

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"


@pytest.fixture(scope="module")
def job_steps() -> list[dict[str, Any]]:
    workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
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


def test_throwaway_step_writes_a_non_empty_system_key(job_steps: list[dict[str, Any]], tmp_path: Path):
    values, _ = _run_throwaway(job_steps, tmp_path)
    assert "SYSTEM_KEY" in values
    assert len(values["SYSTEM_KEY"]) >= 32
    assert re.fullmatch(r"[0-9a-f]+", values["SYSTEM_KEY"])


def test_throwaway_system_key_is_random_per_run(job_steps: list[dict[str, Any]], tmp_path: Path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first, _ = _run_throwaway(job_steps, tmp_path / "a")
    second, _ = _run_throwaway(job_steps, tmp_path / "b")
    assert first.get("SYSTEM_KEY") and second.get("SYSTEM_KEY")
    assert first["SYSTEM_KEY"] != second["SYSTEM_KEY"]


def test_throwaway_system_key_differs_from_other_secrets(job_steps: list[dict[str, Any]], tmp_path: Path):
    values, _ = _run_throwaway(job_steps, tmp_path)
    assert values.get("SYSTEM_KEY")
    assert values.get("ADMIN_PASSPHRASE")
    assert values["SYSTEM_KEY"] != values["ADMIN_PASSPHRASE"]
    assert values["SYSTEM_KEY"] != values.get("BETTER_AUTH_SECRET")


def test_throwaway_step_masks_the_system_key(job_steps: list[dict[str, Any]], tmp_path: Path):
    values, stdout = _run_throwaway(job_steps, tmp_path)
    assert values.get("SYSTEM_KEY")
    masks = [line.removeprefix("::add-mask::") for line in stdout.splitlines() if line.startswith("::add-mask::")]
    assert values["SYSTEM_KEY"] in masks, "SYSTEM_KEY is not masked"


def test_throwaway_step_runs_before_the_test_step(job_steps: list[dict[str, Any]]):
    test_indices = [i for i, s in enumerate(job_steps) if s.get("run") == "pnpm test"]
    assert len(test_indices) == 1
    assert _throwaway_index(job_steps) < test_indices[0]
    test_env = job_steps[test_indices[0]].get("env") or {}
    assert "SYSTEM_KEY" not in test_env
