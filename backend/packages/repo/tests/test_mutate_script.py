"""Story 016-mutate-gate-sandbox-env: the mutation gate runs on a fresh shell and sees new files.

Criterion 1 (script half): `scripts/mutate.sh` exports `LANG3S_ENV_DIR` set to the absolute repo root before it runs
Stryker, so the Stryker sandbox under `frontend/.stryker-tmp/` still finds the repo-root `.env`, even when no variable
is exported in the calling shell.

Criterion 1 and 4 (Vite half): `frontend/vite.config.ts` sets `env: { dir: <LANG3S_ENV_DIR, else ".."> }`, so the
sandbox honours `LANG3S_ENV_DIR`, and `pnpm dev`, `pnpm test` and `pnpm --filter @lang3s/frontend check` (which never
set it, or set it empty) load the repo-root `.env` from `..` exactly as before. The expression is evaluated in node.

Criteria 2 and 3: `scripts/mutate.sh` passes untracked frontend source files to `--mutate`, with the same exclusions it
applies to changed files (tests, `.d.ts`, generated clients, shadcn primitives, gitignored files).

Story 017-mutate-gate-edge-cases:

Criteria 3 and 5: `scripts/mutate.sh` does not pass a file to `--mutate` when it was committed on the branch and then
deleted in the work tree (staged or not) without committing the deletion.

Criteria 4 and 5: `scripts/mutate.sh` passes a frontend source file whose name contains non-ASCII characters to
`--mutate` unescaped (no surrounding quotes, no octal escapes), whether it is untracked, committed on the branch, or an
uncommitted change to a file committed on `main`, even under `LC_ALL=C`. Non-ASCII test files stay excluded.

Story 018-mutate-gate-special-paths:

Criteria 1 and 4: `scripts/mutate.sh` passes a frontend source file whose name (or directory name) contains a double
quote or a backslash to `--mutate` with its name unchanged, whether it is untracked, committed on the branch, staged, or
an uncommitted change to a file committed on `main`. Test files with such names stay excluded. A file with such a name
that was committed on the branch and then deleted in the work tree (unstaged, or staged with `git rm`) is not passed.

Criteria 2 and 3: the `--mutate` entries mutate.sh produces for files under SvelteKit route directories such as `[id]`
and `(main)` match those files when evaluated by Stryker's own `FileMatcher` (run in node from the installed
`@stryker-mutator/core`), and do not match sibling decoy paths, whether the file is untracked or committed. The same
holds for the other glob characters in file and directory names: `*`, `?`, `{`, `}`, `!`, and the extglob forms
`+(..)`, `@(..)`, `!(..)`, `?(..)`, `*(..)`. Commas are a known, accepted limitation (Stryker splits `--mutate` on
commas) and are not covered. These tests skip only when node or the installed `@stryker-mutator/core` package is
missing; if the package is installed but its FileMatcher module has moved, they fail rather than skip.

The script runs in a temporary git work tree with a copy of `scripts/mutate.sh` and a stub `pnpm` that logs
`$LANG3S_ENV_DIR` and its arguments. Stryker never runs.
"""

import json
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


# --------------------------------------------------------------------------------------------------------------------
# Story 017, criteria 3 and 5: files committed on the branch and then deleted in the work tree are not mutated
# --------------------------------------------------------------------------------------------------------------------


def _commit_on_branch(repo: Repo, rel: str) -> None:
    repo.write(rel)
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", f"add {rel}")


def _commit_on_main(repo: Repo, rel: str) -> None:
    """Commit ``rel`` on `main` and fast-forward the story branch to it, so it is unchanged on the branch."""
    repo.git("checkout", "-q", "main")
    _commit_on_branch(repo, rel)
    repo.git("checkout", "-q", "story/test")
    repo.git("merge", "-q", "--ff-only", "main")


@posix_only
def test_017_c3_committed_on_branch_then_deleted_is_not_mutated(repo: Repo):
    """story 017 criteria 3 and 5: a file committed on the branch and deleted (unstaged) in the work tree is not passed
    to `--mutate`, while another changed file still is."""
    _commit_on_branch(repo, "frontend/src/lib/gone.ts")
    (repo.root / "frontend/src/lib/gone.ts").unlink()
    repo.write("frontend/src/lib/new.ts")
    assert _mutated(repo) == {"src/lib/new.ts"}


@posix_only
def test_017_c3_committed_on_branch_then_deleted_and_staged_is_not_mutated(repo: Repo):
    """story 017 criteria 3 and 5: a file committed on the branch whose deletion is staged (`git rm`) but not committed
    is not passed to `--mutate`."""
    _commit_on_branch(repo, "frontend/src/lib/gone.ts")
    repo.git("rm", "-q", "frontend/src/lib/gone.ts")
    repo.write("frontend/src/lib/new.ts")
    assert _mutated(repo) == {"src/lib/new.ts"}


@posix_only
def test_017_c3_committed_on_branch_then_deleted_alongside_committed_change(repo: Repo):
    """story 017 criteria 3 and 5: the deleted file is dropped while other files committed on the branch are kept."""
    _commit_on_branch(repo, "frontend/src/lib/gone.ts")
    _commit_on_branch(repo, "frontend/src/lib/kept.ts")
    (repo.root / "frontend/src/lib/gone.ts").unlink()
    assert _mutated(repo) == {"src/lib/kept.ts"}


@posix_only
@pytest.mark.parametrize("how", ["unstaged", "staged"])
def test_017_c3_only_change_deleted_skips_stryker(repo: Repo, how: str):
    """story 017 criteria 3 and 5: when the only branch change is a committed file now deleted in the work tree,
    Stryker does not run."""
    _commit_on_branch(repo, "frontend/src/lib/gone.ts")
    if how == "staged":
        repo.git("rm", "-q", "frontend/src/lib/gone.ts")
    else:
        (repo.root / "frontend/src/lib/gone.ts").unlink()
    result, calls = repo.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert _stryker_calls(calls) == [], calls


# --------------------------------------------------------------------------------------------------------------------
# Story 017, criteria 4 and 5: non-ASCII file names reach --mutate unescaped
# --------------------------------------------------------------------------------------------------------------------

NON_ASCII = ["frontend/src/lib/café.ts", "frontend/src/lib/日本.ts", "frontend/src/lib/features/naïve/über file.ts"]


def _assert_unescaped(mutated: set[str]) -> None:
    for name in mutated:
        assert '"' not in name and "\\" not in name, f"escaped path passed to --mutate: {name!r}"


@posix_only
@pytest.mark.parametrize("rel", NON_ASCII)
def test_017_c4_untracked_non_ascii_file_is_passed_unescaped(repo: Repo, rel: str):
    """story 017 criteria 4 and 5: an untracked file with a non-ASCII name is passed to `--mutate` as is."""
    assert repo.env["LC_ALL"] == "C"
    repo.write(rel)
    mutated = _mutated(repo)
    _assert_unescaped(mutated)
    assert mutated == {rel.removeprefix("frontend/")}


@posix_only
@pytest.mark.parametrize("rel", NON_ASCII)
def test_017_c4_committed_non_ascii_file_is_passed_unescaped(repo: Repo, rel: str):
    """story 017 criteria 4 and 5: a non-ASCII file committed on the branch is passed to `--mutate` as is."""
    _commit_on_branch(repo, rel)
    mutated = _mutated(repo)
    _assert_unescaped(mutated)
    assert mutated == {rel.removeprefix("frontend/")}


@posix_only
@pytest.mark.parametrize("rel", NON_ASCII)
def test_017_c4_staged_non_ascii_file_is_passed_unescaped(repo: Repo, rel: str):
    """story 017 criteria 4 and 5: a new non-ASCII file that is staged but not committed is passed as is."""
    repo.write(rel)
    repo.git("add", "-A")
    mutated = _mutated(repo)
    _assert_unescaped(mutated)
    assert mutated == {rel.removeprefix("frontend/")}


@posix_only
@pytest.mark.parametrize("rel", NON_ASCII)
def test_017_c4_modified_non_ascii_file_from_main_is_passed_unescaped(repo: Repo, rel: str):
    """story 017 criteria 4 and 5: an uncommitted change to a non-ASCII file committed on `main` is passed as is."""
    _commit_on_main(repo, rel)
    assert _stryker_calls(repo.run()[1]) == [], "the file should not count as changed before it is modified"
    repo.log.unlink(missing_ok=True)
    repo.write(rel, "export const x = 2;\n")
    mutated = _mutated(repo)
    _assert_unescaped(mutated)
    assert mutated == {rel.removeprefix("frontend/")}


@posix_only
def test_017_c4_non_ascii_files_mixed_with_ascii_files(repo: Repo):
    """story 017 criteria 4 and 5: non-ASCII and ASCII files from every source arrive together, unescaped."""
    _commit_on_branch(repo, "frontend/src/lib/café.ts")
    repo.write("frontend/src/lib/existing.ts", "export const a = 2;\n")
    repo.write("frontend/src/lib/日本.ts")
    mutated = _mutated(repo)
    _assert_unescaped(mutated)
    assert mutated == {"src/lib/café.ts", "src/lib/existing.ts", "src/lib/日本.ts"}


@posix_only
@pytest.mark.parametrize(
    "excluded",
    [
        "frontend/src/lib/café.test.ts",
        "frontend/src/lib/日本.spec.ts",
        "frontend/src/lib/café.e2e.ts",
        "frontend/src/lib/components/ui/café.ts",
        "frontend/src/lib/clients/日本.ts",
        "frontend/src/café.d.ts",
        "frontend/src/lib/café.svelte",
    ],
)
@pytest.mark.parametrize("how", ["untracked", "committed"])
def test_017_c4_non_ascii_excluded_files_stay_excluded(repo: Repo, excluded: str, how: str):
    """story 017 criteria 4 and 5: non-ASCII tests, declarations, generated clients, and shadcn primitives are still
    excluded, while a non-ASCII source file next to them is passed."""
    if how == "committed":
        _commit_on_branch(repo, excluded)
    else:
        repo.write(excluded)
    repo.write("frontend/src/lib/naïve.ts")
    mutated = _mutated(repo)
    _assert_unescaped(mutated)
    assert mutated == {"src/lib/naïve.ts"}


# --------------------------------------------------------------------------------------------------------------------
# Story 017, criteria 3 and 5 (review follow-ups): renames and deletions of files from main
# --------------------------------------------------------------------------------------------------------------------


@posix_only
@pytest.mark.parametrize("how", ["committed", "staged", "unstaged"])
def test_017_c3_renamed_file_passes_only_the_new_name(repo: Repo, how: str):
    """story 017 criteria 3 and 5: after a rename of a file from `main` (committed or staged `git mv`, or a plain
    unstaged `mv`), only the new name is passed to `--mutate`, never the old one."""
    _commit_on_main(repo, "frontend/src/lib/old.ts")
    if how == "unstaged":
        (repo.root / "frontend/src/lib/old.ts").rename(repo.root / "frontend/src/lib/renamed.ts")
    else:
        repo.git("mv", "frontend/src/lib/old.ts", "frontend/src/lib/renamed.ts")
        if how == "committed":
            repo.git("commit", "-q", "-m", "rename")
    mutated = _mutated(repo)
    assert "src/lib/old.ts" not in mutated, mutated
    assert mutated == {"src/lib/renamed.ts"}


@posix_only
def test_017_c3_file_from_main_deleted_in_a_branch_commit_is_not_mutated(repo: Repo):
    """story 017 criteria 3 and 5: a file present on `main` and deleted in a committed `git rm` is not passed."""
    _commit_on_main(repo, "frontend/src/lib/gone.ts")
    repo.git("rm", "-q", "frontend/src/lib/gone.ts")
    repo.git("commit", "-q", "-m", "delete")
    repo.write("frontend/src/lib/new.ts")
    assert _mutated(repo) == {"src/lib/new.ts"}


@posix_only
@pytest.mark.parametrize("how", ["unstaged", "staged"])
def test_017_c3_file_from_main_modified_on_branch_then_deleted_is_not_mutated(repo: Repo, how: str):
    """story 017 criteria 3 and 5: a file present on `main`, modified in a branch commit, then deleted in the work tree
    (staged or not) is not passed to `--mutate`."""
    _commit_on_main(repo, "frontend/src/lib/gone.ts")
    repo.write("frontend/src/lib/gone.ts", "export const x = 2;\n")
    repo.git("commit", "-q", "-am", "modify")
    if how == "staged":
        repo.git("rm", "-q", "frontend/src/lib/gone.ts")
    else:
        (repo.root / "frontend/src/lib/gone.ts").unlink()
    repo.write("frontend/src/lib/new.ts")
    assert _mutated(repo) == {"src/lib/new.ts"}


# --------------------------------------------------------------------------------------------------------------------
# Story 017, criteria 4 and 5 (review follow-up): non-ASCII names are unescaped under a UTF-8 locale too
# --------------------------------------------------------------------------------------------------------------------


def _utf8_locale() -> str | None:
    """A UTF-8 locale available on this machine (C.UTF-8 or en_US.UTF-8), or None."""
    try:
        listed = subprocess.run(["locale", "-a"], check=True, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    available = {line.strip().lower().replace("-", "") for line in listed.splitlines()}
    for name in ("C.UTF-8", "en_US.UTF-8"):
        if name.lower().replace("-", "") in available:
            return name
    return None


UTF8_LOCALE = _utf8_locale()


@posix_only
@pytest.mark.parametrize(
    "lc_all",
    [
        pytest.param("C", id="C"),
        pytest.param(
            UTF8_LOCALE or "unavailable",
            id="utf8",
            marks=pytest.mark.skipif(UTF8_LOCALE is None, reason="no UTF-8 locale (C.UTF-8 or en_US.UTF-8)"),
        ),
    ],
)
@pytest.mark.parametrize("how", ["untracked", "committed"])
def test_017_c4_non_ascii_file_is_passed_unescaped_under_any_locale(repo: Repo, lc_all: str, how: str):
    """story 017 criteria 4 and 5: `café.ts` (untracked or committed on the branch) reaches `--mutate` unescaped
    under both `LC_ALL=C` and a UTF-8 locale."""
    repo.env["LC_ALL"] = lc_all
    if how == "committed":
        _commit_on_branch(repo, "frontend/src/lib/café.ts")
    else:
        repo.write("frontend/src/lib/café.ts")
    mutated = _mutated(repo)
    _assert_unescaped(mutated)
    assert mutated == {"src/lib/café.ts"}


# --------------------------------------------------------------------------------------------------------------------
# Story 018, criteria 1 and 4: names with a double quote or a backslash reach --mutate unchanged
# --------------------------------------------------------------------------------------------------------------------

QUOTE_BACKSLASH = [
    pytest.param('frontend/src/lib/a"b.ts', id="quote"),
    pytest.param("frontend/src/lib/a\\b.ts", id="backslash"),
    pytest.param('frontend/src/lib/q"dir/x.ts', id="quote-in-dir"),
    pytest.param("frontend/src/lib/b\\dir/y.ts", id="backslash-in-dir"),
    pytest.param('frontend/src/lib/features/de"mo/my \\ file.ts', id="both-and-space"),
]


def _change(repo: Repo, rel: str, how: str) -> None:
    """Make ``rel`` a changed file on the story branch, the way ``how`` names."""
    if how == "untracked":
        repo.write(rel)
    elif how == "committed":
        _commit_on_branch(repo, rel)
    elif how == "staged":
        repo.write(rel)
        repo.git("add", "--", rel)
    elif how == "modified-from-main":
        _commit_on_main(repo, rel)
        assert _stryker_calls(repo.run()[1]) == [], "the file should not count as changed before it is modified"
        repo.log.unlink(missing_ok=True)
        repo.write(rel, "export const x = 2;\n")
    else:  # pragma: no cover
        raise AssertionError(how)


@posix_only
@pytest.mark.parametrize("how", ["untracked", "committed", "staged", "modified-from-main"])
@pytest.mark.parametrize("rel", QUOTE_BACKSLASH)
def test_018_c1_c4_quote_or_backslash_name_is_passed_unchanged(repo: Repo, rel: str, how: str):
    """story 018 criteria 1 and 4: a source file whose name contains `"` or `\\` (untracked, committed on the branch,
    staged, or modified from `main`) is passed to `--mutate` with its name unchanged, even under `LC_ALL=C`."""
    assert repo.env["LC_ALL"] == "C"
    _change(repo, rel, how)
    assert _mutated(repo) == {rel.removeprefix("frontend/")}


@posix_only
def test_018_c1_c4_quote_and_backslash_files_mixed_with_ordinary_files(repo: Repo):
    """story 018 criteria 1 and 4: quote and backslash names from every source arrive together with ordinary names."""
    _commit_on_branch(repo, 'frontend/src/lib/a"b.ts')
    _commit_on_branch(repo, "frontend/src/lib/plain.ts")
    repo.write("frontend/src/lib/existing.ts", "export const a = 2;\n")
    repo.write("frontend/src/lib/a\\b.ts")
    repo.write("frontend/src/lib/new.ts")
    assert _mutated(repo) == {
        'src/lib/a"b.ts',
        "src/lib/a\\b.ts",
        "src/lib/existing.ts",
        "src/lib/plain.ts",
        "src/lib/new.ts",
    }


@posix_only
@pytest.mark.parametrize(
    "excluded",
    [
        'frontend/src/lib/a"b.test.ts',
        "frontend/src/lib/a\\b.spec.ts",
        'frontend/src/lib/a"b.e2e.ts',
        "frontend/src/lib/components/ui/a\\b.ts",
        'frontend/src/lib/clients/a"b.ts',
        'frontend/src/a"b.d.ts',
        "frontend/src/lib/a\\b.svelte",
        'frontend/scripts/a"b.ts',
    ],
)
@pytest.mark.parametrize("how", ["untracked", "committed"])
def test_018_c1_c4_quote_or_backslash_excluded_files_stay_excluded(repo: Repo, excluded: str, how: str):
    """story 018 criteria 1 and 4: tests, declarations, generated clients, shadcn primitives, and non-source files
    with `"` or `\\` in their names are still excluded, while a quoted source file next to them is passed."""
    if how == "committed":
        _commit_on_branch(repo, excluded)
    else:
        repo.write(excluded)
    repo.write('frontend/src/lib/k"eep.ts')
    assert _mutated(repo) == {'src/lib/k"eep.ts'}


QUOTE_BACKSLASH_NAMES = [
    pytest.param('frontend/src/lib/g"one.ts', id="quote"),
    pytest.param("frontend/src/lib/g\\one.ts", id="backslash"),
    pytest.param('frontend/src/lib/q"dir/b\\dir/gone.ts', id="both-in-dirs"),
]


@posix_only
@pytest.mark.parametrize("how", ["unstaged", "staged"])
@pytest.mark.parametrize("rel", QUOTE_BACKSLASH_NAMES)
def test_018_c1_c4_quote_or_backslash_committed_then_deleted_is_not_mutated(repo: Repo, rel: str, how: str):
    """story 018 criteria 1 and 4: a file whose name contains `"` or `\\`, committed on the branch and then deleted in
    the work tree (unstaged, or staged via `git rm`), is not passed to `--mutate`, while another changed file is."""
    _commit_on_branch(repo, rel)
    if how == "staged":
        repo.git("rm", "-q", "--", rel)
    else:
        (repo.root / rel).unlink()
    repo.write("frontend/src/lib/new.ts")
    assert _mutated(repo) == {"src/lib/new.ts"}


@posix_only
@pytest.mark.parametrize("how", ["unstaged", "staged"])
@pytest.mark.parametrize("rel", QUOTE_BACKSLASH_NAMES)
def test_018_c1_c4_only_change_quote_or_backslash_deleted_skips_stryker(repo: Repo, rel: str, how: str):
    """story 018 criteria 1 and 4: when the only branch change is a committed file with `"` or `\\` in its name that
    is now deleted in the work tree (unstaged or staged), Stryker does not run."""
    _commit_on_branch(repo, rel)
    if how == "staged":
        repo.git("rm", "-q", "--", rel)
    else:
        (repo.root / rel).unlink()
    result, calls = repo.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert _stryker_calls(calls) == [], calls


# --------------------------------------------------------------------------------------------------------------------
# Story 018, criteria 2 and 3: --mutate entries for `[id]` and `(main)` paths match those files in Stryker
# --------------------------------------------------------------------------------------------------------------------

STRYKER_CORE = REPO_ROOT / "frontend" / "node_modules" / "@stryker-mutator" / "core"
STRYKER_FILE_MATCHER = STRYKER_CORE / "dist" / "src" / "config" / "file-matcher.js"

needs_stryker = pytest.mark.skipif(
    NODE is None or not STRYKER_CORE.is_dir(),
    reason="needs node and frontend/node_modules/@stryker-mutator/core (run pnpm install)",
)

# Reads the FileMatcher module URL, the --mutate entries, and the candidate files from argv (never interpolated into
# the script) and prints, for each file, whether any entry matches it the way Stryker matches `--mutate` patterns.
_MATCH_JS = """
const [moduleUrl, entriesJson, filesJson] = process.argv.slice(1);
const { FileMatcher } = await import(moduleUrl);
const matchers = JSON.parse(entriesJson).map((entry) => new FileMatcher(entry, false));
const files = JSON.parse(filesJson);
process.stdout.write(JSON.stringify(Object.fromEntries(files.map((f) => [f, matchers.some((m) => m.matches(f))]))));
"""


def _stryker_matches(cwd: Path, entries: set[str], files: list[str]) -> dict[str, bool]:
    """For each of ``files`` (relative to ``cwd``), whether Stryker's FileMatcher matches it against any entry."""
    assert NODE, "node is required"
    # Only a missing node or Stryker install skips these tests. An installed Stryker whose FileMatcher has moved must
    # fail loudly, or the glob-matching checks would silently stop guarding anything.
    assert STRYKER_FILE_MATCHER.is_file(), (
        f"@stryker-mutator/core is installed at {STRYKER_CORE} but {STRYKER_FILE_MATCHER} is missing; "
        "update STRYKER_FILE_MATCHER to the FileMatcher module of the installed Stryker version"
    )
    result = subprocess.run(
        [
            NODE,
            "--input-type=module",
            "-e",
            _MATCH_JS,
            STRYKER_FILE_MATCHER.as_uri(),
            json.dumps(sorted(entries)),
            json.dumps(files),
        ],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return json.loads(result.stdout)


ROUTE_FILES = [
    pytest.param(
        "frontend/src/routes/(main)/documents/[id]/+page.server.ts",
        [
            "src/routes/(main)/documents/i/+page.server.ts",
            "src/routes/(main)/documents/d/+page.server.ts",
            "src/routes/main/documents/id/+page.server.ts",
            "src/routes/(main)/documents/[id]/+page.ts",
            "src/routes/(main)/documents/[id]/x/+page.server.ts",
        ],
        id="main-and-id",
    ),
    pytest.param(
        "frontend/src/routes/documents/[id]/+page.ts",
        [
            "src/routes/documents/i/+page.ts",
            "src/routes/documents/d/+page.ts",
            "src/routes/documents/id/+page.ts",
            "src/routes/documents/[ix]/+page.ts",
        ],
        id="id-only",
    ),
    pytest.param(
        "frontend/src/routes/(main)/+layout.ts",
        [
            "src/routes/main/+layout.ts",
            "src/routes/(main)/+layout.server.ts",
            "src/routes/(other)/+layout.ts",
            "src/routes/(main)/nested/+layout.ts",
        ],
        id="main-only",
    ),
    pytest.param(
        "frontend/src/routes/[[lang]]/+page.ts",
        ["src/routes/lang/+page.ts", "src/routes/l/+page.ts", "src/routes/[lang]/+page.ts"],
        id="optional-param",
    ),
    pytest.param(
        "frontend/src/routes/[...rest]/+page.ts",
        ["src/routes/rest/+page.ts", "src/routes/r/+page.ts", "src/routes/.../+page.ts"],
        id="rest-param",
    ),
    pytest.param(
        "frontend/src/routes/(app)/items/[id=integer]/+page.server.ts",
        ["src/routes/(app)/items/i/+page.server.ts", "src/routes/app/items/id=integer/+page.server.ts"],
        id="param-matcher",
    ),
]


# Names using the remaining glob characters (no commas: Stryker splits --mutate on commas, an accepted limitation).
GLOB_FILES = [
    pytest.param("frontend/src/lib/a*b.ts", ["src/lib/axb.ts", "src/lib/ab.ts", "src/lib/axyb.ts"], id="star"),
    pytest.param("frontend/src/lib/a?b.ts", ["src/lib/axb.ts", "src/lib/a.b.ts"], id="question"),
    pytest.param("frontend/src/lib/{ab}.ts", ["src/lib/ab.ts", "src/lib/a.ts", "src/lib/b.ts"], id="braces"),
    pytest.param("frontend/src/lib/{a..c}.ts", ["src/lib/a.ts", "src/lib/b.ts", "src/lib/c.ts"], id="brace-range"),
    pytest.param("frontend/src/lib/a!b.ts", ["src/lib/ab.ts", "src/lib/axb.ts"], id="bang"),
    pytest.param("frontend/src/lib/[!a].ts", ["src/lib/b.ts", "src/lib/!.ts"], id="negated-class"),
    pytest.param("frontend/src/lib/**/x.ts", ["src/lib/x.ts", "src/lib/deep/x.ts", "src/lib/a/b/x.ts"], id="globstar"),
    pytest.param(
        "frontend/src/routes/+(main)/x.ts",
        ["src/routes/main/x.ts", "src/routes/mainmain/x.ts"],
        id="extglob-plus",
    ),
    pytest.param("frontend/src/routes/@(main)/x.ts", ["src/routes/main/x.ts"], id="extglob-at"),
    pytest.param(
        "frontend/src/routes/!(main)/x.ts",
        ["src/routes/other/x.ts", "src/routes/main/x.ts"],
        id="extglob-bang",
    ),
    pytest.param("frontend/src/routes/?(main)/x.ts", ["src/routes/main/x.ts"], id="extglob-question"),
    pytest.param(
        "frontend/src/routes/*(main)/x.ts",
        ["src/routes/main/x.ts", "src/routes/mainmain/x.ts"],
        id="extglob-star",
    ),
]


@posix_only
@needs_stryker
@pytest.mark.parametrize("how", ["untracked", "committed"])
@pytest.mark.parametrize(("rel", "decoys"), [*ROUTE_FILES, *GLOB_FILES])
def test_018_c2_c3_special_path_file_matches_in_stryker_and_decoys_do_not(
    repo: Repo, rel: str, decoys: list[str], how: str
):
    """story 018 criteria 2 and 3: the `--mutate` entries for a changed file (untracked or committed) whose path has
    `[id]`, `(main)`, or another glob character (`*`, `?`, `{`, `}`, `!`, extglob) make Stryker's FileMatcher match
    that file, and not sibling paths that a glob character class, group, or over-broad pattern would also match."""
    if how == "committed":
        _commit_on_branch(repo, rel)
    else:
        repo.write(rel)
    entries = _mutated(repo)
    target = rel.removeprefix("frontend/")
    assert len(entries) == 1, entries
    matches = _stryker_matches(repo.root / "frontend", entries, [target, *decoys])
    assert matches[target], f"Stryker would not mutate {target!r}: --mutate entries {sorted(entries)!r}"
    wrongly = [d for d in decoys if matches[d]]
    assert wrongly == [], f"--mutate entries {sorted(entries)!r} also match {wrongly!r}"


@posix_only
@needs_stryker
def test_018_c2_c3_several_route_files_all_match_in_stryker(repo: Repo):
    """story 018 criteria 2 and 3: with several special-path files changed at once (plus an ordinary file), every one
    of them is matched by the comma-separated `--mutate` entries, and no decoy is."""
    targets = [
        "src/routes/(main)/documents/[id]/+page.server.ts",
        "src/routes/(main)/+layout.ts",
        "src/routes/documents/[id]/+page.ts",
        "src/lib/plain.ts",
    ]
    _commit_on_branch(repo, f"frontend/{targets[0]}")
    for t in targets[1:]:
        repo.write(f"frontend/{t}")
    entries = _mutated(repo)
    decoys = ["src/routes/(main)/documents/i/+page.server.ts", "src/routes/main/+layout.ts", "src/lib/other.ts"]
    matches = _stryker_matches(repo.root / "frontend", entries, [*targets, *decoys])
    assert [t for t in targets if not matches[t]] == [], f"--mutate entries {sorted(entries)!r}"
    assert [d for d in decoys if matches[d]] == [], f"--mutate entries {sorted(entries)!r}"


@posix_only
@needs_stryker
@pytest.mark.parametrize(
    "rel",
    ['frontend/src/lib/a"b.ts', "frontend/src/lib/a\\b.ts", 'frontend/src/routes/(main)/q"dir/[id]/+page.ts'],
)
def test_018_c1_c2_quote_or_backslash_file_matches_in_stryker(repo: Repo, rel: str):
    """story 018 criteria 1, 2 and 3: Stryker's FileMatcher matches the `--mutate` entry for a file whose name contains
    `"` or `\\` (also combined with `[id]` and `(main)`)."""
    repo.write(rel)
    entries = _mutated(repo)
    target = rel.removeprefix("frontend/")
    matches = _stryker_matches(repo.root / "frontend", entries, [target])
    assert matches[target], f"Stryker would not mutate {target!r}: --mutate entries {sorted(entries)!r}"
