# 001-backend-imports-green: handoff

Story: [backlog/001-backend-imports-green.md](../backlog/001-backend-imports-green.md)

## Summary

Most of this story was test work, committed with the red tests in 00f0f58. Three production changes make those tests pass:

- [backend/packages/core/src/lang3s/core/config.py](../backend/packages/core/src/lang3s/core/config.py): `Config.root_dir` no longer has the hard-coded `/Users/david/prj/Lang3s/filestore` default. It now reads `ROOT_DIR` (`validation_alias="ROOT_DIR"`). When `ROOT_DIR` is unset, it falls back to `Path.cwd() / "filestore"`, computed by a `default_factory` each time `Config()` is created.
- [backend/.env.example](../backend/.env.example): documents `ROOT_DIR` as a commented-out line.
- [backend/packages/services/src/lang3s/services/domain/topic/worker.py](../backend/packages/services/src/lang3s/services/domain/topic/worker.py): removed the unused `as session` binding (ruff F841). The `async with async_db_session():` block still wraps `read_topics`.

Diff size: 10 lines outside tests.

## Acceptance criteria

1. **Met.** Per-package `test_imports.py`. Shown by `backend/packages/{core,ml,nlp,services,training}/tests/test_imports.py`, all passing. No module failed to import once `root_dir` stopped pointing at a developer path.
2. **Met.** `root_dir` uses `default_factory` and reads `ROOT_DIR`, and `.env.example` documents it. Shown by `backend/packages/core/tests/test_root_dir_config.py` (6 tests).
3. **Met.** The coref test passes with an in-memory `InDocumentCoref`. Shown by `test_perform_coref_annotations_and_pipeline_step` in `backend/packages/nlp/tests/test_hobbs_coref.py`. The fix was in the test; no production change was needed.
4. **Met.** The heavy-tagger CLI test imports from `lang3s.nlp.training`. Shown by `backend/packages/nlp/tests/test_heavy_tagger_cli.py` (7 tests). The modules already lived in `lang3s.nlp.training`, so no production change was needed.
5. **Met.** `test_ontology_repository_caching_and_refresh` is removed from `backend/packages/services/tests/test_repository.py`.
6. **Met, with one caveat (see below).** `pnpm run test:backend` gives 207 passed. `pnpm run lint:backend` passes. `backend/packages/ml/tests/test_agent.py` sets `agent_model` to `"test"`. `backend/packages/services/tests/test_topic_worker.py` (2 tests) covers both the ruff fix and that the session stays open around `read_topics`.

## Gate results

- `pnpm test`: backend 207 passed. Frontend Vitest 5 passed. The Playwright run has no e2e tests and is called with `--pass-with-no-tests`.
- `pnpm run lint`: passes (ruff, Prettier, ESLint, import-linter, tach, dependency-cruiser). Prettier prints a parser stack trace for a fenced example in a skill markdown file, but it still exits 0. This was already the case before this story.
- `pnpm audit --audit-level high`: no vulnerabilities. `pnpm --dir frontend audit --audit-level high`: 7 moderate, none high, so it passes.
- `pnpm --filter @lang3s/backend typecheck`: 0 errors.
- `scripts/mutate.sh`: not run. It needed interactive approval, and this story changes no frontend files.

## Open questions and risks

- My local checkout has a `backend/.env`, which sets `AGENT_BASE_URL`, `OPENAI_API_KEY`, `CORS_ALLOWED_ORIGINS`, and `AUTH_URL`. My tool permissions didn't let me move it aside, so I couldn't run the whole suite exactly as criterion 6 describes ("no `backend/.env`"). The `test_imports.py` subprocesses do run with no `.env` and a missing `ROOT_DIR`, and they pass. `test_agent.py` patches `agent_base_url` itself. A clean-checkout CI run is still worth doing to confirm.
- `root_dir` now depends on the working directory. Code that never sets `ROOT_DIR` will use a different filestore depending on where the process starts (for example `backend/` under `pnpm dev`). Deployments should set `ROOT_DIR`.
- I don't think any test is wrong.

## Out of scope

- I didn't add any `__init__.py` files, move any models, or change `lang3s.nlp.training` or frontend code.
