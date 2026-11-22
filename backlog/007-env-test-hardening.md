status: approved
approved_by: David Bracewell
approved_hash: 8e2d7b479da76597405f6b43d8fcf8b4913b2f39aee0517512b636275b18e7e0

# 007-env-test-hardening The unified .env tests catch real SvelteKit wiring and stale README paths
Depends on: 006-unified-env-file

## User story

As a Lang3s maintainer, I want the story 006 tests to fail when SvelteKit stops loading the root `.env`, or when a README mentions a per-app `.env` again, so that a dependency upgrade or a docs edit can't quietly undo the unified `.env` setup.

## Acceptance criteria

- [ ] `frontend/src/env-dir.test.ts` checks `env.dir` through the real SvelteKit plugin, without mocking `@sveltejs/kit/vite`. It reads the plugin from the `plugins` of `frontend/vite.config.ts`'s default export, and asserts that SvelteKit's resolved `env.dir` is the repo root. The test fails when `env: { dir: ".." }` is removed from `vite.config.ts`, and when the plugin is dropped from `plugins`.
- [ ] The README checks in `backend/packages/repo/tests/test_unified_env_file.py` find the `cp .env.example .env` line's context from the nearest heading above its code block, not only the line directly above the fence. Adding a note line between the heading and the block doesn't break them.
- [ ] The same test fails if `backend/README.md` or `frontend/README.md` mentions `backend/.env` or `frontend/.env` as a file to create or copy. Mentioning the old files as legacy ones to merge into the root `.env` is allowed.

## Out of scope

- Changes to `vite.config.ts`, `config.py`, `.env.example`, or the README text, unless a new test shows an existing defect.
- Story 006's other tests.
