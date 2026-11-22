# 004-stream-system-key: system publishers authenticate to /api/stream with SYSTEM_KEY

Story: [backlog/004-stream-system-key.md](../backlog/004-stream-system-key.md)

## Summary

`POST /api/stream` used to accept system publishers whose `x-lang3s-system-key` header matched `ADMIN_PASSPHRASE`. That one secret also unlocks `/install`. The route now compares the header against a separate private `SYSTEM_KEY`, so each secret can be rotated on its own. The backend sends its `config.system_key` instead of the hard-coded `"changeme"`.

- [frontend/src/routes/api/stream/+server.ts](../frontend/src/routes/api/stream/+server.ts): imports `SYSTEM_KEY` instead of `ADMIN_PASSPHRASE` and passes it to the existing `hashMatch`. `hashMatch` already returns false when either side is empty, so an empty `SYSTEM_KEY` rejects every anonymous publisher. Signed-in users still have `userId` overwritten with their own.
- [frontend/src/env.ts](../frontend/src/env.ts): declares a private `SYSTEM_KEY`. Its description says it must equal the backend's `SYSTEM_KEY`. It has a schema `(value) => value ?? ""` (see the first risk below).
- [frontend/.env.example](../frontend/.env.example): adds `SYSTEM_KEY=""` with a comment saying it must equal the backend's `SYSTEM_KEY` and to generate it with `openssl rand -hex 32`.
- [frontend/README.md](../frontend/README.md): the `ADMIN_PASSPHRASE` row now mentions only `/install`, and there is a new `SYSTEM_KEY` row. The "Live events" bullet says the header must equal `SYSTEM_KEY`.
- [backend/packages/services/src/lang3s/services/domain/ontology/router.py](../backend/packages/services/src/lang3s/services/domain/ontology/router.py): `GET /ontology/stream` sends `config.system_key`, read at request time.
- [backend/.env.example](../backend/.env.example): adds a commented-out `# SYSTEM_KEY=` line saying it must match the frontend's `SYSTEM_KEY`.
- [mprocs.yaml](../mprocs.yaml): adds `SYSTEM_KEY: null` to the frontend's `env`.
- [.github/workflows/ci.yml](../.github/workflows/ci.yml): the throwaway-values step also generates `SYSTEM_KEY` with `openssl rand -hex 32`, masks it, and writes it to `$GITHUB_ENV`.

## Acceptance criteria

1. **Met.** An anonymous request whose header equals `SYSTEM_KEY` is accepted and keeps its own `userId`. The same request with `ADMIN_PASSPHRASE` gets 401. Shown by the `POST /api/stream system publisher (criterion 1)` block in `frontend/src/routes/api/stream/server.test.ts`.
2. **Met.** When `SYSTEM_KEY` is empty, an anonymous request gets 401 whatever the header holds, including an empty header. Shown by the `POST /api/stream with SYSTEM_KEY empty (criterion 2)` block in the same file.
3. **Met.** `env.ts`, `frontend/.env.example`, and the README table are covered. Shown by `frontend/src/system-key-env.test.ts`.
4. **Met.** The backend sends `config.system_key` as the header. Shown by `backend/packages/services/tests/test_ontology_stream.py`, which mocks `httpx.AsyncClient`.
5. **Met.** `backend/.env.example` and `mprocs.yaml` are covered. Shown by the `test_c5_*` tests in `backend/packages/repo/tests/test_system_key_config.py`.
6. **Met locally, CI not yet run.** The CI step generates and masks a random `SYSTEM_KEY` before `pnpm test`. Shown by the `test_c6_*` tests, which run the step's real script. Whether `pnpm test` passes in CI will be visible on the PR.

## Gate results

- `pnpm test`: **pass**. Backend: 265 passed. Frontend: 48 Vitest tests passed. The Playwright build succeeds, and there are no e2e specs.
- `pnpm run lint`: **fails only on a generated file, and only after a mutation run.** In round 3, ruff, ESLint, import-linter, tach, and dependency-cruiser all pass. Prettier warns only on `frontend/reports/mutation/index.html`, which is the Stryker report written by `scripts/mutate.sh`. Running Prettier on every frontend path except `reports/` prints "All matched files use Prettier code style!". See risk 4. In round 3 I was again not permitted to delete `frontend/reports/` (the `rm` needed approval that was not given), so the directory is still there.
- `pnpm audit --audit-level high`: **pass** for both the root and the frontend (round 3). The frontend has 7 moderate findings, which are below the threshold.
- Type checks: `svelte-check` reported 0 errors and basedpyright reported 0 errors.
- `scripts/mutate.sh`: **fail**, with a mutation score of 23.65% against a break threshold of 70%. I re-ran it in round 3 and got the same score as round 1 (`+server.ts` 22.90%, `env.ts` 29.41%; 96 mutants with no coverage). See risk 2. No source file changed after round 1.

## Open questions and risks

1. **`SYSTEM_KEY` is optional in `env.ts`, unlike the other variables.** SvelteKit fails the build when a declared variable without a schema is unset. The local, gitignored `frontend/.env` has no `SYSTEM_KEY`, so the Playwright build in `pnpm test` failed with `env_invalid`. I was not permitted to edit that file. I added `schema: (value) => value ?? ""` instead. An unset key becomes `""`, which fails closed under criterion 2: every anonymous publisher gets 401. The cost is that a missing key is silent instead of a startup error. If you would rather keep it required, delete the `schema` line and add `SYSTEM_KEY=<openssl rand -hex 32>` to your local `frontend/.env`. CI already generates it.
2. **The mutation gate cannot pass in this story.** Stryker mutates whole changed files. 94 of the 96 uncovered mutants are in the existing `GET` and `OPTIONS` handlers of `+server.ts`, which have no tests. Most surviving mutants are `env.ts` description strings, and in `+server.ts` they are response-body messages and the system rate-limit key choice. None of these changed in this story. The implementer can't add tests, and suppressing mutants with `// Stryker disable` would be working around the gate. Raising the score needs a follow-up story with tests for `GET /api/stream`, `OPTIONS`, and the rate-limit key.
3. **Operators must set the key on both sides.** Until `SYSTEM_KEY` is set to the same value in the frontend and backend environments, `GET /ontology/stream` gets 401 from the frontend. This is intended (fail closed), but it changes behavior for anyone relying on `"changeme"` or the admin passphrase.
4. **The mutation gate breaks the lint gate. This is a pre-existing config gap, not something this story caused.** Stryker writes `frontend/reports/mutation/index.html`. That path is ignored only by the root `.gitignore` (`frontend/reports/`). The frontend `lint` script runs `prettier --check .` from `frontend/`, and Prettier reads only `frontend/.gitignore` and `frontend/.prettierignore`. Neither of those lists `reports/`. As a result, any lint run after a mutation run fails with `[warn] reports/mutation/index.html`. The file is untracked and is not part of the diff. I was not permitted to delete it in round 2, and I may not change ignore or Prettier config. Two ways to fix it:
   - Short term: run `rm -rf frontend/reports` before the lint gate.
   - Permanent (recommended): add `reports/` to `frontend/.prettierignore`. This is a lint-config change, so a human should decide on it and make it in a separate gate-change PR. Until then, every lint run after a mutation run fails the same way.
5. **A Prettier "SyntaxError" in the lint log is noise, not a failure.** `frontend/.agents/skills/svelte-core-bestpractices/references/inspect.md` has a code block with `+++` diff-highlight markers. Prettier logs a Babel `Invalid left-hand side in prefix operation` error for that block, but it still exits 0 and prints "All matched files use Prettier code style!" when checking that file alone. The file is unchanged on this branch (last touched on `main` in `fbb0c87`).
6. I don't think any test is wrong.

## Out of scope

- The `/install` flow and its `ADMIN_PASSPHRASE` check.
- The hard-coded `http://localhost:5173` URL in the ontology stream route.
- `SYSTEM_USER`'s use of `config.system_key` in `services/common/security.py`.
- Rate limiting, CORS, and event schemas on `/api/stream`.
- New tests to raise the mutation score of `+server.ts` and `env.ts`.
