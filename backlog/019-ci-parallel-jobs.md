status: approved
approved_by: David Bracewell
approved_hash: 3cf31de3d7bd2ffc600263a39e35eb3ca9d90b7f86ca517fbc6e9680063b60e8

# 019-ci-parallel-jobs Pull request CI runs lint, typecheck, and tests in parallel and stops re-uploading caches
Depends on: none

## User story
As a Lang3s developer, I want pull request CI to finish in about half the time it takes today (12 to 16 minutes, one job running every step in sequence) so that I get review feedback sooner while every pull request is still checked before merge.

## Acceptance criteria
- [ ] `.github/workflows/ci.yml` defines three jobs, Lint, Typecheck, and Test, with no `needs:` between them, so a pull request starts all three at once. Each runs its existing gate command (`pnpm run lint`, `pnpm run typecheck`, `pnpm test`).
- [ ] On a pull request that changes only `backlog/`, each of the three jobs skips every step after its story-only detection step and reports success.
- [ ] Only the Test job installs Playwright browsers and generates the throwaway auth values.
- [ ] The Test job restores Playwright browsers with a SHA-pinned `actions/cache` step keyed on the `playwright` version in `frontend/pnpm-lock.yaml`, and does not download browsers when that cache hits.
- [ ] At most one job saves the uv cache. Today a 3.28 GB uv cache upload takes about 123 seconds on every run.
- [ ] A draft pull request runs no job. Marking it ready for review starts all three.
- [ ] Every job keeps the existing guarantees: triggers only on pull requests to `main` (never `push` or `pull_request_target`), `contents: read` permissions, no secrets, SHA-pinned actions with tag comments, per-pull-request concurrency with `cancel-in-progress`, and a 30-minute timeout.
- [ ] `backend/packages/repo/tests/test_ci_workflow.py` and `test_ci_story_only_skip.py` check the three-job layout and every criterion above, in place of their current one-job assumptions.

## Out of scope
- Running CI locally with `act`.
- Running CI on `push` or on merge to `main`.
- Shrinking the backend dependencies (for example CPU-only PyTorch wheels) to reduce the uv cache size.
- Splitting `pnpm test` into separate backend and frontend jobs.
- Changing what the gate commands run, or any gate configuration.
