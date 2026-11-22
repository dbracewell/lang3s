status: approved
approved_by: David Bracewell
approved_hash: ec8529c519e559a9329c282a82398b5048bf9e2d502923ac380474eea66d77d7

# 002-ci-pr-checks GitHub runs lint, typecheck, and tests on every pull request push
Depends on: 001-backend-imports-green

## User story

As a Lang3s reviewer, I want GitHub to run lint, typecheck, and the test suite on every push to a pull request, so that I can see whether a change is green before I review or merge it, without running the gates locally.

## Acceptance criteria

- [ ] `.github/workflows/ci.yml` triggers only on `pull_request` events whose base branch is `main` (never `pull_request_target` or `push`). It sets top-level `permissions: contents: read`, references no `secrets.*`, and has a `concurrency` group keyed on the pull request number with `cancel-in-progress: true`. Every `uses:` pins a full 40-character commit SHA, with the release tag in a trailing comment.
- [ ] One job runs on `ubuntu-latest`. It sets up Node 24, pnpm from the root `packageManager` field, and uv with Python 3.12. It installs with `pnpm install --frozen-lockfile` in both the repo root and `frontend/`, and with `pnpm uv sync --all-packages --locked`.
- [ ] The job runs `pnpm run lint`, then `pnpm run typecheck`, then `pnpm test`, as separate steps. Playwright browsers are installed with system dependencies (`--with-deps`) before `pnpm test`. Any step that exits non-zero fails the job.
- [ ] The root `package.json` has a `typecheck` script that runs `pnpm --filter @lang3s/backend typecheck` and then `pnpm --filter @lang3s/frontend check`. On `main` it exits 0. No existing script changes.
- [ ] `backend/packages/repo/` is a test-only uv workspace member for repo tooling tests: a `pyproject.toml` named `lang3s-repo` with `[tool.uv] package = false` that declares `pyyaml`, plus a `tests/` folder, and no `src/`. `pnpm uv sync --all-packages --locked` and `pnpm run check-deps` succeed. The repo layout in `AGENTS.md` lists it as test-only.
- [ ] `backend/packages/repo/tests/test_ci_workflow.py` loads `.github/workflows/ci.yml` and the root `package.json`, and asserts each criterion above. It fails if the workflow file is missing.

## Out of scope

- Branch protection and required status checks. A human sets those in GitHub settings after the first green run.
- Running mutation testing or `pnpm audit` in CI.
- Changes to `workflow.env`, `scripts/`, existing `package.json` scripts, or lint and type config.
- Fixing lint, type, or test failures in application code.
- Deploy, release, or artifact-publishing jobs.
