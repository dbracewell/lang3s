# 002-ci-pr-checks: handoff

Story: [backlog/002-ci-pr-checks.md](../backlog/002-ci-pr-checks.md)

## Summary

This story adds a GitHub Actions workflow that runs the lint, typecheck, and test gates on every push to a pull request against `main`. It also adds a test-only uv workspace member that holds the repo tooling tests. The red tests were committed in 7115617.

- [.github/workflows/ci.yml](../.github/workflows/ci.yml) (new): the trigger is `pull_request` with `branches: [main]`, and nothing else. The token is limited to `permissions: contents: read`, and the workflow references no secrets. Concurrency is grouped by `ci-pr-${{ github.event.pull_request.number }}` with `cancel-in-progress: true`. It has one job, `checks`, on `ubuntu-latest`. The steps run in this order:
  1. Checkout, with `persist-credentials: false`.
  2. Node 24.
  3. pnpm, using the version from `packageManager`. No `version` input is set.
  4. uv with Python 3.12.
  5. `pnpm install --frozen-lockfile`, first in the root and then in `frontend/`.
  6. `pnpm uv sync --all-packages --locked`.
  7. `pnpm run lint`, `pnpm run typecheck`, `pnpm exec playwright install --with-deps` (in `frontend/`), and `pnpm test`.

  Every action is pinned to a full commit SHA, with the release tag in a trailing comment. I resolved the SHAs with `git ls-remote`, using the dereferenced commit for annotated tags:
  - `actions/checkout` v7.0.1
  - `actions/setup-node` v7.1.0
  - `pnpm/action-setup` v6.1.1
  - `astral-sh/setup-uv` v9.0.0
- [package.json](../package.json): adds `typecheck`, which runs `pnpm --filter @lang3s/backend typecheck && pnpm --filter @lang3s/frontend check`. No existing script changed.
- [backend/packages/repo/pyproject.toml](../backend/packages/repo/pyproject.toml) (new): `lang3s-repo`, with `[tool.uv] package = false`. It declares `pyyaml>=6.0.3` and has no `src/`. [backend/uv.lock](../backend/uv.lock) was regenerated with `pnpm uv lock`, which only added `lang3s-repo`.
- [AGENTS.md](../AGENTS.md): the Repo layout now lists `packages/repo` as test-only.

Diff size outside tests and lockfiles: about 75 lines.

## Acceptance criteria

1. **Met.** Triggers, permissions, secrets, concurrency, and SHA pins are covered by the `test_c1_*` tests in `backend/packages/repo/tests/test_ci_workflow.py`.
2. **Met.** One ubuntu-latest job with Node 24, pnpm from `packageManager`, uv with Python 3.12, and locked installs. Covered by the `test_c2_*` tests.
3. **Met.** Lint, typecheck, and test run as separate steps in that order, Playwright is installed `--with-deps` before the tests, and nothing has `continue-on-error`. Covered by the `test_c3_*` tests.
4. **Met.** The root `typecheck` script exists and exits 0, and the other scripts are unchanged. Covered by the `test_c4_*` tests.
5. **Met.** The test-only `lang3s-repo` member, the up-to-date lock, `check-deps`, and the AGENTS.md entry are covered by the `test_c5_*` tests.
6. **Met.** The test file loads `ci.yml` and `package.json`, and fails when the workflow is missing. Covered by the `test_c6_*` tests.

## Gate results

- `pnpm test`: backend 243 passed (36 of them are in `packages/repo`). Frontend Vitest: 5 passed. Playwright: no e2e tests.
- `pnpm run lint`: passes. That covers ruff, Prettier, ESLint, import-linter ("1 kept, 0 broken"), tach ("All external dependencies validated"), and dependency-cruiser (no violations).
- `pnpm audit --audit-level high`: no vulnerabilities. `pnpm --dir frontend audit --audit-level high`: 7 moderate and none high, so it passes. This was already the case before this story.
- `scripts/mutate.sh`: not run. It needed interactive approval in my session, and this story changes no frontend files.

## Open questions and risks

- **The workflow has not run on GitHub yet.** Watch the first run:
  - pnpm/action-setup has to provision `pnpm@12.3.4` from `packageManager`.
  - Root-level `pnpm --filter @lang3s/frontend` has to resolve without a root `pnpm-workspace.yaml`. It does locally.
  - `pnpm test:e2e` runs `playwright install` again. After the `--with-deps` step that should do nothing.
- `test_c4_root_typecheck_exits_zero` and `test_c5_check_deps_succeeds` call `pnpm` in a subprocess. As a result, `pnpm test` also runs the full typecheck and `check-deps` (about 15s or more). Both are skipped when `pnpm` is not on PATH.
- A test-only member with no `src/` is outside the basedpyright `include` and tach `source_roots`. I left those configs unchanged, as the story requires. Ruff still lints the test file.
- I don't think any test is wrong.

## Out of scope

- Branch protection and required checks. Mutation testing and `pnpm audit` in CI. Deploy or release jobs. Any change to `workflow.env`, `scripts/`, or lint and type configuration.
