status: approved
approved_by: David Bracewell
approved_hash: 13126fe4047c22fb9a7db460ee1657849fb4cb1c4cb2143a5e4facb66fa27053

# 225-trim-slow-and-redundant-tests Trim slow, redundant, and low-value tests to cut gate times
Depends on: none

## User story
As a developer, I want the default test gate to run only crucial, fast application tests in parallel so that local and CI feedback loops finish in under two minutes instead of ten.

## Context
`pnpm test` currently takes ~10 minutes locally (9,808 tests across 306 files). Almost half of that time (~5 minutes) is spent in `backend/packages/repo/tests/` testing Docker, CI, and release scripts rather than application code, and another ~2.5 minutes is spent on redundant subprocess/import tests, one-off migration tests, and single-threaded pytest execution.

## Acceptance criteria
- [ ] `backend/packages/repo/tests/` is excluded from the default `pnpm run test:backend` command and moved to a separate `pnpm run test:repo` script; CI runs `test:repo` only when `docker/`, `scripts/`, `package.json`, or `.github/` changes.
- [ ] Low-value and self-testing repo suites are removed or pruned: remove `test_no_heavy_barrel_imports.py`, `test_check_stack.py`, and `test_db_{nuke,push,seed,update}_scripts.py`; reduce combinatorial/stress matrices in `test_mutate_script.py`, `test_models_image.py`, and `test_ci_story_only_skip.py` to core behavioral cases.
- [ ] `backend/packages/services/tests/test_annotation_restart.py` trims its 5 slow real-subprocess signal tests (~74s) to at most 1–2 focused subprocess smoke tests while keeping the fast in-process crash-recovery tests.
- [ ] The 5 per-package `test_imports.py` files (including their helper self-tests) and redundant subprocess lazy-import tests are consolidated into a single fast import check or removed where covered by unit tests and static gates.
- [ ] One-off historical Alembic migration tests (`test_alembic_0008_include_in_kb.py`, `test_alembic_0013_annotation_batches.py`, `test_alembic_0014_word_tokenizer.py`, `test_sentence_topics_migration.py`, `test_topic_migration.py`) are removed while `test_alembic.py` remains.
- [ ] Frontend removes `src/system-key-env.test.ts` and `src/lib/features/common/constants.test.ts`, merges `auth-env.test.ts` and `auth-ip.test.ts` into `auth.test.ts`, shares one `vite build` across Playwright E2E tests, and removes `playwright install` from `test:e2e`.
- [ ] Backend `pnpm run test:backend` runs in parallel with `pytest-xdist` (`-n auto`), and `pnpm test`, `pnpm run lint`, and `pnpm run typecheck` all exit `0` with `pnpm test` completing in under 2 minutes locally.

## Out of scope
- Changing production application behavior.
- Removing core domain, NLP, analytics, KB, search, or auth/security unit tests.
- Weakening lint, typecheck, dependency-boundary, or mutation-threshold configurations.
