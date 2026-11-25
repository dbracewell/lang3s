"""Story 006-unified-env-file, criteria 1, 5, and 6: one repo-root ``.env`` for development.

Criterion 1 (files): the root ``.env.example`` replaces ``frontend/.env.example`` and ``backend/.env.example``.

Criterion 5: ``pnpm dev`` (mprocs) and ``pnpm --filter @lang3s/backend dev`` start the backend with ``LANG3S_ENV_FILE``
pointing at the root ``.env``, and both READMEs say to run ``cp .env.example .env`` at the repo root.

Criterion 6: a root ``.dockerignore`` excludes ``.env`` and ``**/.env`` (plus ``.env.*`` and ``**/.env.*``, since Vite
also loads ``.env.local``, ``.env.<mode>``, and ``.env.<mode>.local``), and ``.gitignore`` no longer special-cases
``frontend/.env.example``. (``pnpm test`` passing in CI is enforced by the test gate, not here.)

Story 007-env-test-hardening hardens the README checks:

Criterion 2: the `cp .env.example .env` context is the prose from the nearest heading above its code block, so a
note line between the heading and the block does not break the "repo root" check.

Criterion 3: neither README mentions ``backend/.env`` or ``frontend/.env`` as a file to create or copy. Mentioning
them as legacy files to merge into the root ``.env`` is allowed.
"""

import json
import re
import shlex
from pathlib import Path
from typing import Any

import pytest
import yaml

# tests -> repo -> packages -> backend -> repo root
REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
BACKEND_PACKAGE_JSON = BACKEND_DIR / "package.json"
MPROCS_PATH = REPO_ROOT / "mprocs.yaml"
BACKEND_README = BACKEND_DIR / "README.md"
FRONTEND_README = FRONTEND_DIR / "README.md"
DOCKERIGNORE = REPO_ROOT / ".dockerignore"
GITIGNORE = REPO_ROOT / ".gitignore"

ROOT_DOTENV = REPO_ROOT / ".env"


# --------------------------------------------------------------------------------------------------------------------
# Criterion 1: the per-app examples are gone, replaced by the root one
# --------------------------------------------------------------------------------------------------------------------


def test_c1_root_env_example_exists():
    """criterion 1: the repo root has a .env.example."""
    assert (REPO_ROOT / ".env.example").is_file()


@pytest.mark.parametrize("app", ["frontend", "backend"])
def test_c1_per_app_env_example_is_deleted(app: str):
    """criterion 1: frontend/.env.example and backend/.env.example are deleted."""
    assert not (REPO_ROOT / app / ".env.example").exists(), f"{app}/.env.example should be deleted"


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5: the backend dev script points LANG3S_ENV_FILE at the root .env
# --------------------------------------------------------------------------------------------------------------------


def _backend_dev_script() -> str:
    scripts = json.loads(BACKEND_PACKAGE_JSON.read_text(encoding="utf-8"))["scripts"]
    assert "dev" in scripts, f"backend package.json scripts: {sorted(scripts)}"
    return scripts["dev"]


def _env_assignments(script: str) -> dict[str, str]:
    """Leading ``NAME=value`` words of the script (the POSIX-shell way to set a variable for one command)."""
    assignments: dict[str, str] = {}
    for word in shlex.split(script):
        match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", word)
        if not match:
            break
        assignments[match[1]] = match[2]
    return assignments


def test_c5_backend_dev_script_sets_lang3s_env_file():
    """criterion 5: `pnpm --filter @lang3s/backend dev` sets LANG3S_ENV_FILE for the backend process."""
    script = _backend_dev_script()
    assert "LANG3S_ENV_FILE" in _env_assignments(script), f"dev script does not set LANG3S_ENV_FILE: {script!r}"


def test_c5_backend_dev_script_points_lang3s_env_file_at_the_root_dotenv():
    """criterion 5: LANG3S_ENV_FILE is `../.env`, the root .env relative to backend/, where pnpm runs the script."""
    value = _env_assignments(_backend_dev_script()).get("LANG3S_ENV_FILE")
    assert value == "../.env", f"LANG3S_ENV_FILE={value!r}"
    assert (BACKEND_DIR / value).resolve() == ROOT_DOTENV.resolve()


def test_c5_backend_dev_script_still_starts_the_api():
    """criterion 5 (guard): the dev script still runs the FastAPI service."""
    script = _backend_dev_script()
    assert re.search(r"\buv run python -m lang3s\.services\.apps\.main\b", script), script


@pytest.fixture(scope="module")
def mprocs() -> dict[str, Any]:
    data = yaml.safe_load(MPROCS_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_c5_root_pnpm_dev_runs_the_backend_dev_script(mprocs: dict[str, Any]):
    """criterion 5: root `pnpm dev` (mprocs) starts the backend through `pnpm --filter @lang3s/backend dev`."""
    backend = mprocs["procs"]["backend"]
    assert backend["cmd"] == ["pnpm", "--filter", "@lang3s/backend", "dev"]
    assert backend.get("cwd") == "<CONFIG_DIR>"


def test_c5_mprocs_does_not_unset_lang3s_env_file_for_the_backend(mprocs: dict[str, Any]):
    """criterion 5: mprocs must not clear or override LANG3S_ENV_FILE, so the dev script's value reaches the backend."""
    env = mprocs["procs"]["backend"].get("env") or {}
    assert "LANG3S_ENV_FILE" not in env, f"mprocs backend env sets LANG3S_ENV_FILE={env['LANG3S_ENV_FILE']!r}"


# --------------------------------------------------------------------------------------------------------------------
# Criterion 5: READMEs say to run `cp .env.example .env` at the repo root
# --------------------------------------------------------------------------------------------------------------------

CP_LINE = re.compile(r"^\s*(?:\$\s*)?cp\s+\.env\.example\s+\.env(?:\s|$)")
REPO_ROOT_WORDING = re.compile(r"\brepo(?:sitory)?[- ]root\b", re.IGNORECASE)
STALE_EXAMPLE = re.compile(r"\b(?:backend|frontend)/\.env\.example\b")


FENCE = re.compile(r"^\s*(?:```|~~~)")
HEADING = re.compile(r"^\s{0,3}#{1,6}(?:\s|$)")


def _in_code_block(lines: list[str]) -> list[bool]:
    """For each line, whether it is a fence line or sits inside a fenced code block."""
    flags: list[bool] = []
    inside = False
    for line in lines:
        if FENCE.match(line):
            flags.append(True)
            inside = not inside
        else:
            flags.append(inside)
    return flags


def _cp_line_and_fence(lines: list[str], name: str) -> tuple[int, int]:
    """Index of the one `cp .env.example .env` line, and of the opening fence of the code block holding it."""
    hits = [i for i, line in enumerate(lines) if CP_LINE.match(line)]
    assert len(hits) == 1, f"{name}: expected one `cp .env.example .env` line, found {len(hits)}"
    index = hits[0]
    assert _in_code_block(lines)[index], f"{name}: `cp .env.example .env` is not inside a code block"
    fence = index
    while fence >= 0 and not FENCE.match(lines[fence]):
        fence -= 1
    return index, fence


def _section_prose(lines: list[str], fence: int) -> str:
    """Non-empty prose lines between the nearest Markdown heading above ``fence`` and ``fence`` itself.

    Lines inside code blocks (fences included) are not prose, and headings are only recognized outside code blocks,
    so a ``# comment`` in an earlier bash block neither cuts the section short nor counts as its text.
    """
    in_code = _in_code_block(lines)
    start = 0
    for i in range(fence - 1, -1, -1):
        if not in_code[i] and HEADING.match(lines[i]):
            start = i + 1
            break
    return "\n".join(lines[i] for i in range(start, fence) if lines[i].strip() and not in_code[i])


def _cp_line_and_context_in_text(text: str, name: str) -> tuple[str, str]:
    """The `cp .env.example .env` line, and the prose from the nearest heading above its code block down to it."""
    lines = text.splitlines()
    index, fence = _cp_line_and_fence(lines, name)
    return lines[index], _section_prose(lines, fence)


def _cp_line_and_context(readme: Path) -> tuple[str, str]:
    return _cp_line_and_context_in_text(readme.read_text(encoding="utf-8"), readme.name)


def _says_repo_root(line: str, prose: str) -> bool:
    return bool(REPO_ROOT_WORDING.search(line) or REPO_ROOT_WORDING.search(prose))


@pytest.mark.parametrize("readme", [BACKEND_README, FRONTEND_README], ids=["backend", "frontend"])
def test_c5_readme_says_cp_env_example_at_the_repo_root(readme: Path):
    """criterion 5: the README's `cp .env.example .env` is stated to run at the repo root."""
    line, prose = _cp_line_and_context(readme)
    assert _says_repo_root(line, prose), (
        f"{readme.relative_to(REPO_ROOT)}: neither the cp line {line!r} nor the section text above its code block "
        f"{prose!r} says it runs at the repo root"
    )


@pytest.mark.parametrize("readme", [BACKEND_README, FRONTEND_README], ids=["backend", "frontend"])
def test_c5_readme_cp_line_does_not_say_to_copy_inside_an_app_folder(readme: Path):
    """criterion 5: the cp line does not say to run it inside frontend/ or backend/ ("this folder")."""
    line, _ = _cp_line_and_context(readme)
    assert not re.search(r"this folder|\bfrontend/|\bbackend/", line, re.IGNORECASE), line


@pytest.mark.parametrize("readme", [BACKEND_README, FRONTEND_README], ids=["backend", "frontend"])
def test_c5_readme_does_not_reference_deleted_per_app_env_examples(readme: Path):
    """criterion 5: no `cp backend/.env.example` (or any reference to the deleted per-app examples) remains."""
    text = readme.read_text(encoding="utf-8")
    assert "cp backend/.env.example" not in text
    assert "cp frontend/.env.example" not in text
    stale = STALE_EXAMPLE.findall(text)
    assert stale == [], f"{readme.relative_to(REPO_ROOT)} still references {stale}"


@pytest.mark.parametrize("readme", [BACKEND_README, FRONTEND_README], ids=["backend", "frontend"])
def test_c5_readme_cp_is_not_preceded_by_cd_into_an_app_folder(readme: Path):
    """criterion 5: the code block does not `cd` into frontend/ or backend/ before the cp line."""
    lines = readme.read_text(encoding="utf-8").splitlines()
    index, fence = _cp_line_and_fence(lines, readme.name)
    block = lines[fence + 1 : index]
    cds = [line for line in block if re.match(r"^\s*cd\s+(?:\./)?(?:frontend|backend)\b", line)]
    assert cds == [], f"{readme.relative_to(REPO_ROOT)} cds into an app folder before cp: {cds}"


# --------------------------------------------------------------------------------------------------------------------
# Story 007, criterion 2: the cp line's context runs from the nearest heading above its code block
# --------------------------------------------------------------------------------------------------------------------

SAMPLE_WITH_NOTE = """# Sample app

## Setup

Run these from the repo root.

> Note: you need Node.js and uv installed first.

```bash
pnpm install
cp .env.example .env
```
"""

SAMPLE_WITHOUT_REPO_ROOT = """# Sample app

From the repo root, read the overview first.

## Setup

Run these from this folder.

> Note: you need Node.js and uv installed first.

```bash
pnpm install
cp .env.example .env
```
"""

SAMPLE_WITH_EARLIER_BASH_COMMENT = """## Setup

From the repo root:

```bash
# install everything
pnpm install
```

Then, still there:

```bash
cp .env.example .env
```
"""


def test_s007_c2_context_includes_prose_above_a_note_line():
    """story 007 criterion 2: a note line between the heading and the block does not hide the "repo root" prose."""
    line, prose = _cp_line_and_context_in_text(SAMPLE_WITH_NOTE, "sample")
    assert CP_LINE.match(line)
    assert "Run these from the repo root." in prose
    assert "> Note: you need Node.js and uv installed first." in prose
    assert _says_repo_root(line, prose)


def test_s007_c2_context_stops_at_the_nearest_heading():
    """story 007 criterion 2: "repo root" in an earlier section does not count; the check fails for this sample."""
    line, prose = _cp_line_and_context_in_text(SAMPLE_WITHOUT_REPO_ROOT, "sample")
    assert "Run these from this folder." in prose
    assert "From the repo root, read the overview first." not in prose
    assert "# Sample app" not in prose
    assert "## Setup" not in prose
    assert not _says_repo_root(line, prose)


def test_s007_c2_context_excludes_blank_and_fence_lines():
    """story 007 criterion 2: the context holds only non-empty, non-fence lines."""
    _, prose = _cp_line_and_context_in_text(SAMPLE_WITH_NOTE, "sample")
    lines = prose.splitlines()
    assert all(line.strip() for line in lines), lines
    assert not any(line.lstrip().startswith("```") for line in lines), lines


def test_s007_c2_bash_comment_in_an_earlier_block_is_not_a_heading():
    """story 007 criterion 2: `# install everything` inside a code block does not cut the section short."""
    line, prose = _cp_line_and_context_in_text(SAMPLE_WITH_EARLIER_BASH_COMMENT, "sample")
    assert "From the repo root:" in prose
    assert "Then, still there:" in prose
    assert "# install everything" not in prose
    assert "pnpm install" not in prose
    assert _says_repo_root(line, prose)


SAMPLE_REPO_ROOT_ONLY_IN_EARLIER_BLOCK = """## Setup

Install the tools:

```bash
# run this at the repo root
pnpm install
```

Then:

```bash
cp .env.example .env
```
"""


def test_s007_c2_repo_root_inside_an_earlier_code_block_does_not_count():
    """story 007 criterion 2: "repo root" in an earlier code block of the section is code, not prose."""
    line, prose = _cp_line_and_context_in_text(SAMPLE_REPO_ROOT_ONLY_IN_EARLIER_BLOCK, "sample")
    assert "# run this at the repo root" not in prose
    assert prose.splitlines() == ["Install the tools:", "Then:"]
    assert not _says_repo_root(line, prose)


def test_s007_c2_context_without_any_heading_starts_at_the_top():
    """story 007 criterion 2 (edge): with no heading above, the context is everything above the block."""
    text = "Run this at the repo root.\n\nMore notes.\n\n```bash\ncp .env.example .env\n```\n"
    line, prose = _cp_line_and_context_in_text(text, "sample")
    assert prose.splitlines() == ["Run this at the repo root.", "More notes."]
    assert _says_repo_root(line, prose)


def test_s007_c2_cp_line_outside_a_code_block_is_rejected():
    """story 007 criterion 2 (error): a cp line not inside any code block fails the helper's own check."""
    with pytest.raises(AssertionError, match="not inside a code block"):
        _cp_line_and_context_in_text("## Setup\n\ncp .env.example .env\n", "sample")


SAMPLE_UNFENCED_CP_AFTER_A_BLOCK = """## Setup

From the repo root:

```bash
pnpm install
```

cp .env.example .env
"""


def test_s007_c2_unfenced_cp_line_after_an_earlier_block_is_rejected():
    """story 007 criterion 2 (error): an earlier block's closing fence is not taken as the cp line's opening fence."""
    with pytest.raises(AssertionError, match="not inside a code block"):
        _cp_line_and_context_in_text(SAMPLE_UNFENCED_CP_AFTER_A_BLOCK, "sample")


def test_s007_c2_more_than_one_cp_line_is_rejected():
    """story 007 criterion 2 (error): two cp lines are ambiguous, so the helper rejects them."""
    text = "## Setup\n\n```bash\ncp .env.example .env\ncp .env.example .env\n```\n"
    with pytest.raises(AssertionError, match="expected one"):
        _cp_line_and_context_in_text(text, "sample")


# --------------------------------------------------------------------------------------------------------------------
# Story 007, criterion 3: no README says to create or copy backend/.env or frontend/.env
# --------------------------------------------------------------------------------------------------------------------

# `backend/.env` or `frontend/.env` (optionally `./` or `../` first), but not `.env.example`, `.env.local`, ...,
# and not `mybackend/.env`
PER_APP_ENV = r"(?<![\w-])(?:\.{1,2}/)?(?:backend|frontend)/\.env(?!\.?[\w-])"
PER_APP_ENV_RE = re.compile(PER_APP_ENV)
# shell commands whose arguments are files they write: cp/mv/install (last argument), touch/tee (every argument)
SHELL_WRITE = re.compile(r"(?:^|[\s`;&|(]|\$)(cp|mv|install|touch|tee)\s+([^`;&|#\n]*)")
REDIRECT_TO_PER_APP_ENV = re.compile(r">{1,2}\s*[`'\"]?" + PER_APP_ENV)
# a redirection word (`2>/dev/null`, `>`, `<`, `2>&1`); a bare operator's file is the next word
REDIRECTION = re.compile(r"^\d*[<>]")
BARE_REDIRECTION = re.compile(r"^\d*(?:[<>]{1,2}|>&|<&)$")
ROOT_ENV_RE = re.compile(r"(?:\./)?\.env")
CREATE_VERBS = (
    r"create|created|creating|copy|copied|copying|cp|touch|touched|make|made|making|add|added|adding"
    r"|write|written|wrote|writing|save|saved|saving|rename|renamed|renaming"
)
# verb first ("Copy `.env.example` to `backend/.env`") or path first ("`backend/.env` should be created")
PROSE_CREATE_OR_COPY = re.compile(
    rf"\b(?:{CREATE_VERBS})\b.*?{PER_APP_ENV}|{PER_APP_ENV}.*?\b(?:{CREATE_VERBS})\b", re.IGNORECASE
)
# migration prose: "... from your legacy `backend/.env` into the root `.env`"
COPY_FROM_PER_APP_INTO_ROOT = re.compile(
    rf"\bfrom\b[^`.;]*?[`'\"]?{PER_APP_ENV}[`'\"]?\s+(?:in)?to\s+(?:the\s+|your\s+)?(?:repo(?:sitory)?[- ])?root\b",
    re.IGNORECASE,
)
LEGACY_WORDING = re.compile(r"\b(?:legacy|old|older|previous|stale|leftover)\b", re.IGNORECASE)
MERGE_WORDING = re.compile(r"\b(?:merge|move|fold|migrate|combine)\b", re.IGNORECASE)
ROOT_WORDING = re.compile(r"\broot\b", re.IGNORECASE)


def _file_args(words: str) -> list[str]:
    """The file arguments of a command: no options, no redirections, no subshell parentheses or quotes."""
    args: list[str] = []
    skip_next = False
    for word in words.split():
        word = word.strip("`'\"()")
        if skip_next:
            skip_next = False
            continue
        if REDIRECTION.match(word):
            skip_next = bool(BARE_REDIRECTION.fullmatch(word))
            continue
        if word and not word.startswith("-"):
            args.append(word)
    return args


def _shell_writes_per_app_env(line: str) -> bool:
    for match in SHELL_WRITE.finditer(line):
        args = _file_args(match[2])
        if not args:
            continue
        targets = args if match[1] in ("touch", "tee") else args[-1:]
        if any(PER_APP_ENV_RE.fullmatch(target) for target in targets):
            return True
    return bool(REDIRECT_TO_PER_APP_ENV.search(line))


def _without_copies_into_root(line: str) -> str:
    """The line minus migrations into the root `.env`: a `cp`/`mv`/`install` whose target is the root `.env`, and
    "from `backend/.env` into the root" prose. The per-app file is only their source, so they do not create one."""
    for match in reversed(list(SHELL_WRITE.finditer(line))):
        args = _file_args(match[2])
        if match[1] in ("cp", "mv", "install") and len(args) >= 2 and ROOT_ENV_RE.fullmatch(args[-1]):
            line = line[: match.start(1)] + line[match.end() :]
    return COPY_FROM_PER_APP_INTO_ROOT.sub("", line)


def _is_legacy_merge_note(line: str) -> bool:
    return bool(LEGACY_WORDING.search(line) and MERGE_WORDING.search(line) and ROOT_WORDING.search(line))


def _says_to_create_per_app_env(line: str) -> bool:
    """Whether the line tells the reader to create or copy `backend/.env` or `frontend/.env`.

    Shell commands that write one (a `cp`/`mv`/`install` target, `touch`/`tee`, or a `>` redirect) always count.
    Prose ("create"/"copy" ... `backend/.env`, or `backend/.env` ... "created"/"copied") counts unless it calls the
    file a legacy one to merge into the root. Copying a per-app file *into* the root `.env` (a migration) is allowed.

    Negated advice ("Do not create `backend/.env`") is deliberately flagged: telling negation apart from instructions
    would open loopholes ("don't forget to create `backend/.env`"), so READMEs should phrase it another way.
    """
    if not PER_APP_ENV_RE.search(line):
        return False
    if _shell_writes_per_app_env(line):
        return True
    rest = _without_copies_into_root(line)
    return bool(PROSE_CREATE_OR_COPY.search(rest)) and not _is_legacy_merge_note(rest)


CREATES_PER_APP_ENV = [
    "cp .env.example backend/.env",
    "cp .env.example frontend/.env",
    "$ cp .env.example ./backend/.env",
    "cp -n .env.example ../frontend/.env      # then fill it in",
    "Copy `.env.example` to `frontend/.env`",
    "Copy `.env.example` to `backend/.env`.",
    "Create `backend/.env` with your DATABASE_URL.",
    "touch frontend/.env",
    "echo 'DATABASE_URL=postgres://...' > backend/.env",
    "echo PUBLIC_BACKEND_URL=http://localhost:23000 >> frontend/.env",
    "Run `cp .env.example backend/.env` first.",
    "mv .env frontend/.env",
    # passive or path-first phrasing
    "`backend/.env` should be created from `.env.example`.",
    "`frontend/.env` must be copied from `.env.example`.",
    "`backend/.env` is written by the setup script.",
    "Your settings are saved in `frontend/.env`.",
    "`backend/.env` gets added next to `pyproject.toml`.",
    # a cp whose target is a per-app .env is flagged even when the source is the other per-app .env
    "cp backend/.env frontend/.env",
]

DOES_NOT_CREATE_PER_APP_ENV = [
    "If you still have a legacy `backend/.env`, merge it into the root `.env`",
    "If you have an old `frontend/.env`, fold its values into the repo-root `.env` and delete it.",
    "Move the settings from your old `backend/.env` into the root `.env`.",
    "cp .env.example .env",
    "Copy `.env.example` to `.env` at the repo root.",
    "`vite.config.ts` sets SvelteKit's `env.dir` to the repo root.",
    "The backend reads `../.env` (the root .env), not `backend/.env.example`.",
    "cp backend/.env.example.bak notes.txt",
    "Create the `backend/.envrc` file if you use direnv.",
    # migration notes: the per-app file is the source, the root .env the target
    "Copy values from your legacy `backend/.env` into the root `.env`.",
    "To migrate, run `cp backend/.env .env` and delete the old `backend/.env`.",
    "cp frontend/.env .env",
    # `mybackend/.env` is not the backend app's .env
    "Create `mybackend/.env` for the sandbox project.",
]


@pytest.mark.parametrize("line", CREATES_PER_APP_ENV)
def test_s007_c3_classifier_flags_creating_or_copying_a_per_app_env(line: str):
    """story 007 criterion 3: commands and prose that create or copy backend/.env or frontend/.env are flagged."""
    assert _says_to_create_per_app_env(line), line


@pytest.mark.parametrize("line", DOES_NOT_CREATE_PER_APP_ENV)
def test_s007_c3_classifier_allows_legacy_merge_notes_and_root_env(line: str):
    """story 007 criterion 3: legacy-merge notes, the root .env, and other files are not flagged."""
    assert not _says_to_create_per_app_env(line), line


def test_s007_c3_classifier_does_not_excuse_a_cp_command_with_legacy_wording():
    """story 007 criterion 3 (edge): legacy wording does not excuse a cp that writes a per-app .env."""
    line = "cp .env.example backend/.env   # legacy layout; merge it into the root .env later"
    assert _says_to_create_per_app_env(line)


@pytest.mark.parametrize(
    "line",
    [
        "(cp .env.example backend/.env)",
        "cp .env.example backend/.env 2>/dev/null",
        "cp .env.example frontend/.env >/dev/null 2>&1",
        "(cd . && cp .env.example frontend/.env)",
        "cp .env.example backend/.env < /dev/null",
    ],
)
def test_s007_c3_shell_write_target_ignores_subshell_parens_and_redirections(line: str):
    """story 007 criterion 3 (edge): a subshell `)` or a trailing redirection is not mistaken for the cp target."""
    assert _shell_writes_per_app_env(line), line


@pytest.mark.parametrize(
    "line",
    [
        "(cp .env.example backend/.env)   # legacy layout; merge it into the root .env later",
        "cp .env.example frontend/.env 2>/dev/null   # old layout; merge it into the root .env later",
    ],
)
def test_s007_c3_legacy_wording_does_not_excuse_a_subshell_or_redirected_cp(line: str):
    """story 007 criterion 3 (edge): legacy wording on the line does not excuse a subshell or redirected cp."""
    assert _says_to_create_per_app_env(line), line


@pytest.mark.parametrize("readme", [BACKEND_README, FRONTEND_README], ids=["backend", "frontend"])
def test_s007_c3_readme_does_not_say_to_create_or_copy_a_per_app_env(readme: Path):
    """story 007 criterion 3: the README never says to create or copy backend/.env or frontend/.env."""
    lines = readme.read_text(encoding="utf-8").splitlines()
    offenders = [f"{n}: {line}" for n, line in enumerate(lines, start=1) if _says_to_create_per_app_env(line)]
    assert offenders == [], f"{readme.relative_to(REPO_ROOT)} says to create or copy a per-app .env: {offenders}"


# --------------------------------------------------------------------------------------------------------------------
# Criterion 6: .dockerignore and .gitignore
# --------------------------------------------------------------------------------------------------------------------


def _ignore_lines(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]


def test_c6_root_dockerignore_exists():
    """criterion 6: there is a .dockerignore at the repo root."""
    assert DOCKERIGNORE.is_file(), "no root .dockerignore"


DOTENV_PATTERNS = [".env", "**/.env", ".env.*", "**/.env.*"]


@pytest.mark.parametrize("pattern", DOTENV_PATTERNS)
def test_c6_dockerignore_excludes_dotenv_files(pattern: str):
    """criterion 6: the root .dockerignore excludes `.env`, `**/.env`, and the Vite variants `.env.*`, `**/.env.*`."""
    assert DOCKERIGNORE.is_file(), "no root .dockerignore"
    lines = _ignore_lines(DOCKERIGNORE)
    assert pattern in lines, f".dockerignore lines: {lines}"


@pytest.mark.parametrize("pattern", DOTENV_PATTERNS)
def test_c6_dockerignore_does_not_re_include_dotenv_files(pattern: str):
    """criterion 6: no later `!` rule re-includes the .env files."""
    assert DOCKERIGNORE.is_file(), "no root .dockerignore"
    lines = _ignore_lines(DOCKERIGNORE)
    assert f"!{pattern}" not in lines, f".dockerignore re-includes {pattern}"


def test_c6_gitignore_no_longer_special_cases_frontend_env_example():
    """criterion 6: .gitignore has no `!frontend/.env.example` line."""
    lines = _ignore_lines(GITIGNORE)
    assert not any("frontend/.env.example" in line for line in lines), "found a frontend/.env.example rule"


def test_c6_gitignore_still_ignores_dotenv_files_and_keeps_the_example():
    """criterion 6 (guard): .gitignore still ignores `.env*` and still re-includes `.env.example`."""
    lines = _ignore_lines(GITIGNORE)
    assert ".env*" in lines
    assert "!.env.example" in lines
    assert lines.index(".env*") < lines.index("!.env.example"), "`!.env.example` must come after `.env*`"
