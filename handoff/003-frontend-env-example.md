# 003-frontend-env-example: handoff

Story: [backlog/003-frontend-env-example.md](../backlog/003-frontend-env-example.md)

## Summary

[frontend/.env.example](../frontend/.env.example) now has one documented assignment for each of the five keys of `variables` in [frontend/src/env.ts](../frontend/src/env.ts): `AUTH_DATABASE_URL`, `ORIGIN`, `BETTER_AUTH_SECRET`, `ADMIN_PASSPHRASE`, and `PUBLIC_BACKEND_URL`.

- `PUBLIC_BACKEND_URL` was missing. It is now added as `http://localhost:23000`.
- `ORIGIN` was `""`. It is now `http://localhost:5173`.
- `ORIGIN` and `ADMIN_PASSPHRASE` had no comment. Each assignment now has one or more `#` lines directly above it that say what the variable is for. These comments follow the descriptions in `env.ts`.
- `BETTER_AUTH_SECRET` and `ADMIN_PASSPHRASE` stay `""`. The comment above each one says to generate a value with `openssl rand -hex 32`.

The red tests are in [frontend/src/env-example.test.ts](../frontend/src/env-example.test.ts), committed in 9cae889. No test file or source file changed. The diff is about 20 lines.

## Acceptance criteria

1. **Met.** There is exactly one assignment per `variables` key, including `PUBLIC_BACKEND_URL`, and no others. Shown by `criterion 1/5: has exactly one NAME= line per key of variables, and no others` and `criterion 1: assigns PUBLIC_BACKEND_URL`.
2. **Met.** Every assignment is directly preceded by a non-empty `#` comment. Shown by `criterion 2: every assignment is directly preceded by a non-empty # comment`.
3. **Met.** The local-development values are correct. Shown by the three `criterion 3: non-secret ...` cases.
4. **Met.** Both secrets are `""`, and each comment mentions `openssl rand -hex 32`. Shown by the `criterion 4: ...` cases.
5. **Met.** The test file imports `variables`, reads `.env.example`, and names each missing, extra, and duplicate key. Shown by the `env-example checker` describe block and the criterion 1/5 test. These tests were written by the test-writer.

## Gate results

- `pnpm test`: passes.
  - Backend: 252 passed.
  - Frontend Vitest: 3 files and 21 tests passed.
  - Playwright: no e2e tests (`--pass-with-no-tests`).
- `pnpm run lint`: passes. That covers ruff, Prettier, ESLint, import-linter ("1 kept, 0 broken"), tach, and dependency-cruiser (no violations).
- `pnpm audit --audit-level high`: no known vulnerabilities.
- `pnpm --dir frontend audit --audit-level high`: 7 moderate and none high, so it passes. This was already the case before this story.
- `scripts/mutate.sh`: not run. It needed interactive approval in my session. It would skip anyway, because `.env.example` is not a mutable `frontend/src/**/*.ts` source file.

## Open questions and risks

- `ORIGIN` is now a working value instead of `""`. A copied `.env` therefore runs on the default Vite port as is. Anyone who serves the app on a different port has to change it.
- I don't think any test is wrong. The test's own parser accepts `NAME=` lines with optional leading whitespace and ignores commented-out assignments. That matches the criteria.

## Out of scope

- Changes to `frontend/src/env.ts`, `mprocs.yaml`, or `frontend/README.md`.
- Backend environment files and settings.
- Real secret values, and any tooling that generates `.env` files.
