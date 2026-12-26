status: approved
approved_by: David Bracewell
approved_hash: ddb911f3446e2ca55c268f82e53d645eec150fd7a0508655a30007764d230ef6

# 177-auth-module-test-timeouts Stop the auth module tests timing out under load
Depends on: none

## User story
As a developer, I want the auth module tests to pass on a busy machine so that a failing `pnpm test` means something is broken.

## Context
`auth-env.test.ts` and `auth-ip.test.ts` in `frontend/src/lib/server/` import `auth.ts` inside each test. The first import loads better-auth, its plugins and better-sqlite3, and that time counts against Vitest's default 5 second test limit. Alone, the tests pass in under a second. In full `pnpm test` runs, where the browser and node projects run at once, they have timed out during stories 171, 172 and 173, and each time a rerun passed.

## Acceptance criteria
- [ ] Loading better-auth, its plugins and better-sqlite3 for the first time no longer counts against the time limit of any single test in `auth-env.test.ts` or `auth-ip.test.ts`.
- [ ] `auth-env.test.ts` still fails if `auth.ts` stops throwing "AUTH_DATABASE_URL is not set" when the database path is empty.
- [ ] Each test in `auth-ip.test.ts` still gets a fresh copy of `auth.ts` that reads that test's `ADDRESS_HEADER`, and every existing case and assertion is kept.
- [ ] `pnpm test` exits 0 five times in a row on the developer's machine, with no timeout in either file. The pull request lists the five results.

## Out of scope
- Changing `auth.ts` or any login behavior.
- Raising the test limit for the whole project, adding automatic retries, or skipping tests. A longer limit for the one setup step that loads the libraries is allowed.
- Other slow tests.
