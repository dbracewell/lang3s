"""Story 071-db-reset-env-and-analytics, criteria 1 and 5: the frontend `auth:migrate` script loads the root `.env`.

Interface under test: `frontend/package.json` script `auth:migrate`, which must be exactly

    node --env-file-if-exists=../.env node_modules/auth/dist/index.mjs migrate --config src/lib/server/auth.ts --yes

`node_modules/.bin/auth` is a shell shim, so node has to run the `auth` package's entry file directly, and Node rejects
`--env-file-if-exists` in `NODE_OPTIONS`. Loading `../.env` this way matches `auth:nuke`, so `AUTH_DATABASE_URL` set
only in the repo-root `.env` reaches `src/lib/server/auth.ts`.

Criterion 5 (root `db:push` and `db:update` still call `pnpm --filter @lang3s/frontend auth:migrate` after the backend
step) is already asserted by `test_db_nuke_scripts.py`, `test_db_push_scripts.py` and `test_db_update_scripts.py`.
"""

import json
import shlex
from pathlib import Path

import pytest

# tests -> repo -> packages -> backend -> repo root
REPO_ROOT = Path(__file__).resolve().parents[4]
FRONTEND_DIR = REPO_ROOT / "frontend"
FRONTEND_PACKAGE_JSON = FRONTEND_DIR / "package.json"
AUTH_PACKAGE_DIR = FRONTEND_DIR / "node_modules" / "auth"

ENTRY = "node_modules/auth/dist/index.mjs"
FRONTEND_AUTH_MIGRATE = f"node --env-file-if-exists=../.env {ENTRY} migrate --config src/lib/server/auth.ts --yes"
FRONTEND_AUTH_NUKE_ENV = "--env-file-if-exists=../.env"

needs_node_modules = pytest.mark.skipif(
    not AUTH_PACKAGE_DIR.is_dir(), reason="frontend/node_modules is not installed (run `pnpm install`)"
)


def _scripts(path: Path) -> dict[str, str]:
    return json.loads(path.read_text(encoding="utf-8"))["scripts"]


def _auth_migrate() -> str:
    scripts = _scripts(FRONTEND_PACKAGE_JSON)
    assert "auth:migrate" in scripts, f"frontend/package.json scripts: {sorted(scripts)}"
    return scripts["auth:migrate"]


def test_c1_frontend_auth_migrate_script_is_exact():
    """criterion 1: `auth:migrate` runs the auth CLI entry file with node and the root .env, then `migrate --config
    src/lib/server/auth.ts --yes`."""
    assert _auth_migrate() == FRONTEND_AUTH_MIGRATE


def test_c1_frontend_auth_migrate_loads_the_root_env_like_auth_nuke():
    """criterion 1: `auth:migrate` starts with `node --env-file-if-exists=../.env`, the same flag `auth:nuke` uses."""
    argv = shlex.split(_auth_migrate())
    assert argv[:2] == ["node", FRONTEND_AUTH_NUKE_ENV], argv
    assert FRONTEND_AUTH_NUKE_ENV in shlex.split(_scripts(FRONTEND_PACKAGE_JSON)["auth:nuke"])


def test_c1_frontend_auth_migrate_still_runs_migrate_with_the_auth_config():
    """criterion 1: the script still ends with `migrate --config src/lib/server/auth.ts --yes`."""
    argv = shlex.split(_auth_migrate())
    assert argv[-4:] == ["migrate", "--config", "src/lib/server/auth.ts", "--yes"], argv
    assert (FRONTEND_DIR / "src/lib/server/auth.ts").is_file()


def test_c1_frontend_auth_migrate_sets_no_node_options():
    """criterion 1: the env file is loaded by a node flag, not through NODE_OPTIONS, which Node rejects for it."""
    assert "NODE_OPTIONS" not in _auth_migrate()


@needs_node_modules
def test_c1_frontend_auth_migrate_entry_file_exists():
    """criterion 1: the file node runs exists relative to frontend/ and is the `auth` package's `auth` bin."""
    argv = shlex.split(_auth_migrate())
    assert len(argv) > 2, argv
    entry = argv[2]
    assert (FRONTEND_DIR / entry).is_file(), f"missing {FRONTEND_DIR / entry}"
    package = json.loads((AUTH_PACKAGE_DIR / "package.json").read_text(encoding="utf-8"))
    bins = package.get("bin") or {}
    assert isinstance(bins, dict) and "auth" in bins, bins
    assert (AUTH_PACKAGE_DIR / bins["auth"]).resolve() == (FRONTEND_DIR / entry).resolve()
