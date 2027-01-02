"""Core behavioral tests for `scripts/mutate.sh` (changed/untracked selection, exclusions, deletions,
LANG3S_ENV_DIR export, special filenames, and SvelteKit route glob escaping).

Runs in a temporary git work tree with a stub `pnpm`. Stryker never executes.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
MUTATE_SH = REPO_ROOT / "scripts" / "mutate.sh"
STRYKER_CORE = REPO_ROOT / "frontend" / "node_modules" / "@stryker-mutator" / "core"
STRYKER_FILE_MATCHER = STRYKER_CORE / "dist" / "src" / "config" / "file-matcher.js"

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")
GIT = shutil.which("git")
NODE = shutil.which("node")
needs_stryker = pytest.mark.skipif(
    NODE is None or not STRYKER_CORE.is_dir(),
    reason="needs node and frontend/node_modules/@stryker-mutator/core",
)
UNSET = "<unset>"


def _stub_pnpm(bin_dir: Path, log: Path) -> None:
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


@posix_only
def test_committed_staged_modified_and_untracked_files_are_mutated(repo: Repo):
    repo.write("frontend/src/lib/committed.ts")
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "change")
    repo.write("frontend/src/lib/staged.ts")
    repo.git("add", "frontend/src/lib/staged.ts")
    repo.write("frontend/src/lib/existing.ts", "export const a = 2;\n")
    repo.write("frontend/src/lib/untracked.ts")
    assert _mutated(repo) == {
        "src/lib/committed.ts",
        "src/lib/staged.ts",
        "src/lib/existing.ts",
        "src/lib/untracked.ts",
    }


@posix_only
def test_excluded_and_gitignored_files_are_skipped(repo: Repo):
    for excluded in (
        "frontend/src/lib/a.test.ts",
        "frontend/src/lib/a.spec.ts",
        "frontend/src/lib/a.e2e.ts",
        "frontend/src/lib/components/ui/x.ts",
        "frontend/src/lib/clients/y.ts",
        "frontend/src/z.d.ts",
        "frontend/src/lib/ignored.ts",
        "frontend/src/lib/a.svelte",
        "frontend/scripts/tool.ts",
        "backend/packages/core/src/lang3s/core/new.py",
    ):
        repo.write(excluded)
    result, calls = repo.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert _stryker_calls(calls) == []


@posix_only
def test_no_changes_skips_stryker(repo: Repo):
    result, calls = repo.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert _stryker_calls(calls) == []


@posix_only
@pytest.mark.parametrize("how", ["unstaged", "staged"])
def test_committed_then_deleted_file_is_not_mutated(repo: Repo, how: str):
    repo.write("frontend/src/lib/gone.ts")
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "add gone")
    if how == "staged":
        repo.git("rm", "-q", "frontend/src/lib/gone.ts")
    else:
        (repo.root / "frontend/src/lib/gone.ts").unlink()
    repo.write("frontend/src/lib/new.ts")
    assert _mutated(repo) == {"src/lib/new.ts"}


@posix_only
def test_exports_absolute_repo_root_as_lang3s_env_dir_from_any_cwd(repo: Repo):
    repo.write("frontend/src/lib/new.ts")
    result, calls = repo.run(cwd=repo.root / "frontend")
    assert result.returncode == 0, result.stdout + result.stderr
    stryker = _stryker_calls(calls)
    assert len(stryker) == 1
    env_dir, argv = stryker[0]
    assert env_dir != UNSET and Path(env_dir).is_absolute()
    assert Path(env_dir).resolve() == repo.root.resolve()
    assert argv[:6] == ["--filter", "@lang3s/frontend", "exec", "stryker", "run", "--mutate"]


@posix_only
def test_special_filenames_are_passed_unescaped_under_c_locale(repo: Repo):
    names = [
        "frontend/src/lib/my file.ts",
        "frontend/src/lib/café.ts",
        'frontend/src/lib/a"b.ts',
        "frontend/src/lib/a\\b.ts",
    ]
    for rel in names:
        repo.write(rel)
    assert _mutated(repo) == {rel.removeprefix("frontend/") for rel in names}


_MATCH_JS = """
const [moduleUrl, entriesJson, filesJson] = process.argv.slice(1);
const { FileMatcher } = await import(moduleUrl);
const matchers = JSON.parse(entriesJson).map((entry) => new FileMatcher(entry, false));
const files = JSON.parse(filesJson);
process.stdout.write(JSON.stringify(Object.fromEntries(files.map((f) => [f, matchers.some((m) => m.matches(f))]))));
"""


@posix_only
@needs_stryker
def test_sveltekit_route_paths_match_in_stryker_and_decoys_do_not(repo: Repo):
    assert NODE and STRYKER_FILE_MATCHER.is_file()
    targets = [
        "src/routes/(main)/documents/[id]/+page.server.ts",
        "src/routes/(main)/+layout.ts",
        "src/lib/plain.ts",
    ]
    for t in targets:
        repo.write(f"frontend/{t}")
    entries = _mutated(repo)
    decoys = [
        "src/routes/(main)/documents/i/+page.server.ts",
        "src/routes/main/+layout.ts",
        "src/lib/other.ts",
    ]
    result = subprocess.run(
        [
            NODE,
            "--input-type=module",
            "-e",
            _MATCH_JS,
            STRYKER_FILE_MATCHER.as_uri(),
            json.dumps(sorted(entries)),
            json.dumps([*targets, *decoys]),
        ],
        cwd=repo.root / "frontend",
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    matches = json.loads(result.stdout)
    assert [t for t in targets if not matches[t]] == []
    assert [d for d in decoys if matches[d]] == []
