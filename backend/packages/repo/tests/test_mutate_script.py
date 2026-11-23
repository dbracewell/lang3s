"""Story 016-mutate-gate-sandbox-env: the mutation gate runs on a fresh shell and sees new files.

Criterion 1 (script half): `scripts/mutate.sh` exports `LANG3S_ENV_DIR` set to the absolute repo root before it runs
Stryker, so the Stryker sandbox under `frontend/.stryker-tmp/` still finds the repo-root `.env`, even when no variable
is exported in the calling shell.

Criterion 1 and 4 (Vite half): `frontend/vite.config.ts` sets `env: { dir: <LANG3S_ENV_DIR, else ".."> }`, so the
sandbox honours `LANG3S_ENV_DIR`, and `pnpm dev`, `pnpm test` and `pnpm --filter @lang3s/frontend check` (which never
set it, or set it empty) load the repo-root `.env` from `..` exactly as before. The expression is evaluated in node.

Criteria 2 and 3: `scripts/mutate.sh` passes untracked frontend source files to `--mutate`, with the same exclusions it
applies to changed files (tests, `.d.ts`, generated clients, shadcn primitives, gitignored files).

The script runs in a temporary git work tree with a copy of `scripts/mutate.sh` and a stub `pnpm` that logs
`$LANG3S_ENV_DIR` and its arguments. Stryker never runs.
"""

import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

# tests -> repo -> packages -> backend -> repo root
REPO_ROOT = Path(__file__).resolve().parents[4]
MUTATE_SH = REPO_ROOT / "scripts" / "mutate.sh"
VITE_CONFIG = REPO_ROOT / "frontend" / "vite.config.ts"

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")

GIT = shutil.which("git")
NODE = shutil.which("node")

UNSET = "<unset>"


def _stub_pnpm(bin_dir: Path, log: Path) -> None:
    """A stub `pnpm` that logs `$LANG3S_ENV_DIR` (or `<unset>`) and each argument on one tab-separated line."""
    path = bin_dir / "pnpm"
    path.write_text(
        "#!/bin/sh\n"
        f'line="${{LANG3S_ENV_DIR-{UNSET}}}"\n'
        'for arg in "$@"; do line="$line\t$arg"; done\n'
        f'printf "%s\\n" "$line" >> "{log}"\n'
        "exit 0\n",
        encoding="utf-8",
    )
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class Repo:
    """A temporary git work tree on a story branch off `main`, with `scripts/mutate.sh` and a stub `pnpm`."""

    def __init__(self, tmp_path: Path) -> None:
        assert GIT, "git is required"
        self.root = (tmp_path / "work").resolve()
        self.root.mkdir()
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.log = tmp_path / "pnpm.log"
        _stub_pnpm(self.bin, self.log)
        # A minimal, clean environment: none of the repo-root .env variables, no global git config.
        self.env = {
            "PATH": os.pathsep.join([str(self.bin), str(Path(GIT).parent), "/usr/bin", "/bin"]),
            "HOME": str(self.home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "LC_ALL": "C",
        }
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "commit.gpgsign", "false")
        (self.root / "scripts").mkdir()
        shutil.copy2(MUTATE_SH, self.root / "scripts" / "mutate.sh")
        self.write("frontend/src/lib/existing.ts", "export const a = 1;\n")
        self.write(".gitignore", "frontend/src/lib/ignored.ts\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "baseline")
        self.git("checkout", "-q", "-b", "story/test")

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True, capture_output=True, timeout=30)

    def write(self, rel: str, text: str = "export const x = 1;\n") -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run(self, cwd: Path | None = None) -> tuple[subprocess.CompletedProcess[str], list[tuple[str, list[str]]]]:
        """Run mutate.sh (by absolute path) against `main` from ``cwd`` (default: the work tree root).

        Returns the process and the stub's (LANG3S_ENV_DIR, argv) calls.
        """
        result = subprocess.run(
            ["bash", str(self.root / "scripts" / "mutate.sh"), "main"],
            cwd=cwd or self.root,
            env=self.env,
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        lines = self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []
        calls = [(parts[0], parts[1:]) for parts in (line.split("\t") for line in lines)]
        return result, calls


def _stryker_calls(calls: list[tuple[str, list[str]]]) -> list[tuple[str, list[str]]]:
    return [(env_dir, argv) for env_dir, argv in calls if "stryker" in argv]


def _mutated(repo: Repo, cwd: Path | None = None) -> set[str]:
    """The files mutate.sh passed to `--mutate` (relative to frontend/), asserting it ran Stryker exactly once."""
    result, calls = repo.run(cwd)
    assert result.returncode == 0, result.stdout + result.stderr
    stryker = _stryker_calls(calls)
    assert len(stryker) == 1, (calls, result.stdout, result.stderr)
    argv = stryker[0][1]
    assert "--mutate" in argv, argv
    return set(argv[argv.index("--mutate") + 1].split(","))


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    if GIT is None:
        pytest.skip("git is not installed")
    return Repo(tmp_path)


# --------------------------------------------------------------------------------------------------------------------
# Criteria 2 and 3: untracked frontend source files are passed to --mutate
# --------------------------------------------------------------------------------------------------------------------


@posix_only
def test_c2_c3_untracked_frontend_source_file_is_mutated(repo: Repo):
    """criteria 2 and 3: a new, unstaged, uncommitted `frontend/src/lib/new.ts` is passed to `--mutate`."""
    repo.write("frontend/src/lib/new.ts")
    assert "src/lib/new.ts" in _mutated(repo)


@posix_only
def test_c2_c3_only_untracked_file_still_runs_stryker(repo: Repo):
    """criteria 2 and 3: when the only change is an untracked source file, Stryker runs on exactly that file."""
    repo.write("frontend/src/lib/features/demo/new.ts")
    assert _mutated(repo) == {"src/lib/features/demo/new.ts"}


@posix_only
@pytest.mark.parametrize(
    "excluded",
    [
        "frontend/src/lib/new.test.ts",
        "frontend/src/lib/new.spec.ts",
        "frontend/src/lib/new.e2e.ts",
        "frontend/src/lib/components/ui/x.ts",
        "frontend/src/lib/clients/y.ts",
        "frontend/src/z.d.ts",
        "frontend/src/lib/ignored.ts",
        "frontend/src/lib/new.svelte",
        "frontend/scripts/tool.ts",
        "backend/packages/core/src/lang3s/core/new.py",
    ],
)
def test_c2_untracked_excluded_files_are_not_mutated(repo: Repo, excluded: str):
    """criterion 2: untracked files get the same exclusions as changed files, and gitignored files are skipped."""
    repo.write("frontend/src/lib/new.ts")
    repo.write(excluded)
    mutated = _mutated(repo)
    assert "src/lib/new.ts" in mutated
    assert excluded.removeprefix("frontend/") not in mutated, mutated
    assert not any(f.endswith(Path(excluded).name) for f in mutated if f != "src/lib/new.ts"), mutated


@posix_only
def test_c2_committed_and_uncommitted_changes_are_still_mutated(repo: Repo):
    """criterion 2 (regression guard): committed and uncommitted changes are still mutated alongside untracked ones."""
    repo.write("frontend/src/lib/committed.ts")
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "change")
    repo.write("frontend/src/lib/existing.ts", "export const a = 2;\n")
    repo.write("frontend/src/lib/new.ts")
    assert _mutated(repo) == {"src/lib/committed.ts", "src/lib/existing.ts", "src/lib/new.ts"}


@posix_only
def test_c2_committed_change_is_mutated_without_untracked_files(repo: Repo):
    """criterion 2 (regression guard): a committed change alone is still passed to `--mutate`."""
    repo.write("frontend/src/lib/committed.ts")
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "change")
    assert _mutated(repo) == {"src/lib/committed.ts"}


@posix_only
def test_c2_staged_only_new_file_is_mutated(repo: Repo):
    """criterion 2 (regression guard): a new file that is staged (`git add`) but not committed is mutated."""
    repo.write("frontend/src/lib/staged.ts")
    repo.git("add", "frontend/src/lib/staged.ts")
    assert _mutated(repo) == {"src/lib/staged.ts"}


@posix_only
def test_c2_uncommitted_deletion_of_tracked_file_is_not_mutated(repo: Repo):
    """criterion 2 (regression guard): a file committed on main and deleted in the work tree is not passed on."""
    (repo.root / "frontend/src/lib/existing.ts").unlink()
    repo.write("frontend/src/lib/new.ts")
    assert _mutated(repo) == {"src/lib/new.ts"}


@posix_only
def test_c2_c3_untracked_file_with_space_in_name_is_passed_intact(repo: Repo):
    """criteria 2 and 3 (regression guard): an untracked file whose name has a space reaches `--mutate` intact."""
    repo.write("frontend/src/lib/my file.ts")
    assert _mutated(repo) == {"src/lib/my file.ts"}


@posix_only
def test_c2_no_changes_skips_stryker(repo: Repo):
    """criterion 2 (regression guard): with no changed or untracked source files, Stryker does not run."""
    result, calls = repo.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert _stryker_calls(calls) == [], calls


@posix_only
def test_c2_only_excluded_untracked_files_skips_stryker(repo: Repo):
    """criterion 2: untracked files that are all excluded do not trigger a Stryker run."""
    repo.write("frontend/src/lib/new.test.ts")
    repo.write("frontend/src/lib/components/ui/x.ts")
    repo.write("frontend/src/lib/ignored.ts")
    result, calls = repo.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert _stryker_calls(calls) == [], calls


# --------------------------------------------------------------------------------------------------------------------
# Criterion 1 (script half): mutate.sh exports LANG3S_ENV_DIR as the absolute repo root
# --------------------------------------------------------------------------------------------------------------------


@posix_only
def test_c1_mutate_exports_absolute_repo_root_as_env_dir(repo: Repo):
    """criterion 1: in a clean shell, Stryker is launched with LANG3S_ENV_DIR set to the absolute repo root."""
    assert "LANG3S_ENV_DIR" not in repo.env
    repo.write("frontend/src/lib/existing.ts", "export const a = 2;\n")
    result, calls = repo.run()
    assert result.returncode == 0, result.stdout + result.stderr
    stryker = _stryker_calls(calls)
    assert len(stryker) == 1, calls
    env_dir = stryker[0][0]
    assert env_dir != UNSET, "mutate.sh did not export LANG3S_ENV_DIR"
    assert Path(env_dir).is_absolute(), env_dir
    assert Path(env_dir).resolve() == repo.root.resolve(), env_dir


@posix_only
@pytest.mark.parametrize("where", ["frontend", "outside"])
def test_c1_c2_mutate_works_from_any_cwd(repo: Repo, tmp_path: Path, where: str):
    """criteria 1 and 2 (regression guard): invoked by absolute path from a subdirectory or from outside the repo,
    mutate.sh still exports the absolute repo root and still mutates the untracked file."""
    repo.write("frontend/src/lib/new.ts")
    if where == "frontend":
        cwd = repo.root / "frontend"
    else:
        cwd = tmp_path / "elsewhere"
        cwd.mkdir()
    result, calls = repo.run(cwd)
    assert result.returncode == 0, result.stdout + result.stderr
    stryker = _stryker_calls(calls)
    assert len(stryker) == 1, (calls, result.stdout, result.stderr)
    env_dir, argv = stryker[0]
    assert env_dir != UNSET, "mutate.sh did not export LANG3S_ENV_DIR"
    assert Path(env_dir).is_absolute(), env_dir
    assert Path(env_dir).resolve() == repo.root.resolve(), env_dir
    assert "src/lib/new.ts" in argv[argv.index("--mutate") + 1].split(","), argv


@posix_only
def test_c1_mutate_still_runs_the_frontend_stryker_command(repo: Repo):
    """criterion 1 (regression guard): Stryker runs through `pnpm --filter @lang3s/frontend exec stryker run`."""
    repo.write("frontend/src/lib/existing.ts", "export const a = 2;\n")
    result, calls = repo.run()
    assert result.returncode == 0, result.stdout + result.stderr
    stryker = _stryker_calls(calls)
    assert len(stryker) == 1, calls
    argv = stryker[0][1]
    assert argv[:6] == ["--filter", "@lang3s/frontend", "exec", "stryker", "run", "--mutate"], argv


# --------------------------------------------------------------------------------------------------------------------
# Criteria 1 and 4 (Vite half): env.dir honours LANG3S_ENV_DIR and falls back to ".."
# --------------------------------------------------------------------------------------------------------------------

ENV_DIR_RE = re.compile(r"\benv:\s*\{\s*dir:\s*(?P<expr>[^,}]+?)\s*,?\s*\}")


def _env_dir_expr() -> str:
    text = VITE_CONFIG.read_text(encoding="utf-8")
    matches = ENV_DIR_RE.findall(text)
    assert len(matches) == 1, f"expected one `env: {{ dir: ... }}` in vite.config.ts, found {matches}"
    return matches[0]


def _eval_env_dir(env_dir: str | None) -> str:
    """Evaluate the config's `env.dir` expression in node with LANG3S_ENV_DIR set to ``env_dir`` (or unset)."""
    assert NODE, "node is required"
    env = {k: v for k, v in os.environ.items() if k != "LANG3S_ENV_DIR"}
    if env_dir is not None:
        env["LANG3S_ENV_DIR"] = env_dir
    result = subprocess.run(
        [NODE, "-e", f"process.stdout.write(String({_env_dir_expr()}))"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.stdout


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize(
    ("env_dir", "expected"),
    [
        pytest.param(None, "..", id="unset-falls-back-to-parent"),
        pytest.param("", "..", id="empty-falls-back-to-parent"),
        pytest.param("/abs/repo/root", "/abs/repo/root", id="set-is-honoured"),
    ],
)
def test_c1_c4_vite_env_dir_evaluates_lang3s_env_dir(env_dir: str | None, expected: str):
    """criteria 1 and 4: `env.dir` is LANG3S_ENV_DIR when set (as mutate.sh does), else `..` (dev, test, check),
    including when LANG3S_ENV_DIR is set but empty."""
    assert _eval_env_dir(env_dir) == expected
