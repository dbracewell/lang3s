status: approved
approved_by: David Bracewell
approved_hash: 0588a5711caf2a3ee5baf586068fef0d922ee3a34729399d34d44d31d64cc928

# 016-mutate-gate-sandbox-env The mutation gate runs on a fresh shell and sees new files
Depends on: none

## User story
As a Lang3s developer, I want `pnpm run mutate` to mutation-test every frontend source file my branch adds or changes without any environment variables exported in my shell, so that the mutation gate actually checks new code instead of failing to start or skipping it.

## Acceptance criteria
- [ ] With the repo-root `.env` present and none of its variables exported in the shell, `pnpm run mutate` on a branch that changes a frontend source file runs Stryker on that file and exits 0 when the score meets the `break` threshold. Today Stryker fails with "Failed to initialize projects" because the sandbox under `frontend/.stryker-tmp/` resolves the Vite `env.dir` of `..` to a folder with no `.env`.
- [ ] `scripts/mutate.sh` includes untracked frontend source files (new files not yet staged or committed) in the files it passes to `--mutate`, using the same exclusions it applies to changed files.
- [ ] A repo test creates an untracked frontend source file in a temporary git work tree, or stubs `git`, and asserts the file is passed to `--mutate`.
- [ ] `pnpm dev`, `pnpm test`, and `pnpm --filter @lang3s/frontend check` still load the repo-root `.env` exactly as before.

## Out of scope
- Changing the mutation score thresholds or the `mutate` globs in `frontend/stryker.config.mjs`.
- Adding a Python mutation tool.
- Changing which variables `.env.example` lists.
