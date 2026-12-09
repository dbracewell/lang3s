status: approved
approved_by: David Bracewell
approved_hash: ba2b50f9b0a0488126e16e69f13cf8e27195fb76e96fc61aaab65156ae96ecb2

# 093-dependabot-vulnerable-deps Clear open Dependabot alerts by upgrading vulnerable transitive dependencies
Depends on: none

## User story
As a Lang3s maintainer, I want the vulnerable transitive dependencies flagged by Dependabot upgraded to patched versions so that the 37 open alerts close and stay closed.

## Acceptance criteria
- [ ] `backend/uv.lock` resolves `filelock` to version `4.3.0` or later (currently `4.2.7`, pulled in by `torch`, `huggingface-hub` and `datasets`; 30 alerts).
- [ ] `frontend/pnpm-lock.yaml` resolves every `qs` to `6.16.1` or later (currently `6.15.1` via `@stryker-mutator/core` → `typed-rest-client`; 5 alerts).
- [ ] `frontend/pnpm-lock.yaml` resolves every `minimatch` to `11.0.8` or later and every `postcss-selector-parser` to `6.1.5` or later (currently `minimatch@10.2.6` via ESLint and `postcss-selector-parser@6.0.10` via `@tailwindcss/typography`; 3 alerts). Any pnpm override used to force a version is declared in the frontend workspace's existing pnpm config with a comment naming the advisory.
- [ ] A test in `backend/packages/repo/tests/` parses both lockfiles and fails if any of the four packages above resolves below its minimum patched version.
- [ ] `pnpm test`, `pnpm run lint`, `pnpm run typecheck` and `pnpm run mutate` all exit `0` with the upgraded versions.

## Out of scope
- Upgrading direct dependencies beyond what the patched transitive versions require.
- Changing Dependabot configuration, CI workflows, or any gate config.
- Alerts opened after this story is approved.
