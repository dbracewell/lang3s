status: approved
approved_by: David Bracewell
approved_hash: 39a2800f33fe1befde909ac23edf680e3172ee00eac66c306abd061374a53183

# 001-backend-imports-green Backend imports cleanly and its tests pass on any machine

Depends on: the housekeeping PR that deletes lang3s.training.heavy_tagger and runs Prettier over the frontend

## User story

As a Lang3s developer, I want every backend module to import cleanly and the backend tests to pass on a fresh checkout without local model files, so that a failing story gate always means a new regression, not old breakage or a missing filestore.

## Acceptance criteria

- [ ] Each backend package (`core`, `ml`, `nlp`, `services`, `training`) has `backend/packages/PKG/tests/test_imports.py`. It imports every module under `lang3s.PKG` in a subprocess with `ROOT_DIR` set to a directory that doesn't exist. It uses `pkgutil.walk_packages` with an `onerror` handler, skips `__main__` modules, and fails listing every module that raised.
- [ ] `Config.root_dir` has no developer-specific default. It reads the `ROOT_DIR` environment variable and, when that's unset, equals `Path.cwd() / "filestore"`. `backend/.env.example` documents `ROOT_DIR`.
- [ ] `test_perform_coref_annotations_and_pipeline_step` in `backend/packages/nlp/tests/test_hobbs_coref.py` passes with no model files under `ROOT_DIR`. It stubs `get_in_document_coref_model` instead of loading `coref-old.pt`, and resets the module's cached model so test order can't matter.
- [ ] `backend/packages/nlp/tests/test_heavy_tagger_cli.py` imports `iob`, `sentenceclf`, `train_classifier`, and `train_iob` from `lang3s.nlp.training`, and its `monkeypatch.setattr` targets point at `lang3s.nlp.training`. Every existing assertion is kept, and the file passes.
- [ ] `test_ontology_repository_caching_and_refresh` is deleted from `backend/packages/services/tests/test_repository.py`, because `test_get_ontology_singleton_and_refresh` in `backend/packages/nlp/tests/test_ontology.py` already covers that caching.
- [ ] With `ROOT_DIR` unset and no model files under it, `pnpm run test:backend` and `pnpm run lint:backend` exit 0. The ruff error in `backend/packages/services/src/lang3s/services/domain/topic/worker.py` is fixed by removing the unused `as session` binding and keeping the session open around `read_topics`.

## Out of scope

- Coverage for behavior that has no tests today. Each package gets its own coverage story.
- Changes to `lang3s.nlp.training` beyond what these criteria require.
- Frontend code and gate configuration (workflow.env, scripts/, lint, type, and dependency-check config).
- Moving model files or changing where models are loaded from, other than the `root_dir` default.
