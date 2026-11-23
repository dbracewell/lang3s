status: approved
approved_by: David Bracewell
approved_hash: e03149d36d43468a66406043c0fb6b06a0905a1043749ede6e8a4028db8eea31

# 017-mutate-gate-edge-cases The mutation gate passes for every frontend source file a branch can touch
Depends on: 016-mutate-gate-sandbox-env

## User story
As a Lang3s developer, I want `pnpm run mutate` to pass on a branch that changes any frontend source file, including `src/env.ts` and `rate-limiter.ts`, so that the gate never blocks a story because of an existing gap in the gate or the tests.

## Acceptance criteria
- [ ] On a branch that changes `frontend/src/env.ts`, `pnpm run mutate` runs Stryker and the initial test run passes. Today `frontend/src/env-dir.test.ts` computes the repo root as `../..` from its own file, which inside `frontend/.stryker-tmp/sandbox-*/` points at `frontend/.stryker-tmp/`, not the repo root.
- [ ] `pnpm run mutate` on a branch that changes `frontend/src/lib/features/common/events/lib/rate-limiter.ts` exits 0. Today the file scores 62.96 against a `break` threshold of 70.
- [ ] `scripts/mutate.sh` does not pass a file to `--mutate` when that file was committed on the branch and then deleted in the working tree without committing.
- [ ] `scripts/mutate.sh` passes a frontend source file whose name contains non-ASCII characters to `--mutate` unescaped.
- [ ] A repo test covers each `scripts/mutate.sh` case above in a temporary git work tree.

## Out of scope
- Changing the mutation score thresholds or the `mutate` globs in `frontend/stryker.config.mjs`.
- Adding a Python mutation tool.
