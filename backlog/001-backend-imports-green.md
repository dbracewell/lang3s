status: approved
approved_by: David Bracewell
approved_hash: 73581917742a30e759d934dd3bb36944f1fe4d835ae86dce585cece6aa379096

# 001-backend-imports-green Backend imports cleanly and its tests pass on any machine

## User story

As a Lang3s developer, I want every backend module to import cleanly and the backend tests to pass on a fresh checkout without local model files or a `backend/.env`, so that a failing story gate always means a new regression, not old breakage or a missing filestore.

## Acceptance criteria

- [ ] Each backend package (`core`, `ml`, `nlp`, `services`, `training`) has `backend/packages/PKG/tests/test_imports.py`. In a subprocess with `ROOT_DIR` set to a directory that doesn't exist, it finds every `.py` file under `backend/packages/PKG/src/lang3s/PKG`, including folders without `__init__.py` such as `services/domain` and `ml/extra`. It skips `__main__.py`, imports each module, and fails listing every module that raised.
- [ ] `Config.root_dir` has no developer-specific default. It reads the `ROOT_DIR` environment variable and, when that's unset, equals `Path.cwd() / "filestore"`, computed each time `Config()` is created (`default_factory`). `backend/.env.example` documents `ROOT_DIR` as a commented-out line.
- [ ] `test_perform_coref_annotations_and_pipeline_step` in `backend/packages/nlp/tests/test_hobbs_coref.py` passes with no model files under `ROOT_DIR`. It uses `monkeypatch` to make `lang3s.nlp.pipeline.coref._pipeline_step.get_in_document_coref_model` return an in-memory `InDocumentCoref()` and to set `lang3s.nlp.pipeline.coref._indoc_coref._coref` to `None`.
- [ ] `backend/packages/nlp/tests/test_heavy_tagger_cli.py` imports `iob`, `sentenceclf`, `train_classifier`, and `train_iob` from `lang3s.nlp.training`, and its `monkeypatch.setattr` targets point at `lang3s.nlp.training`. Every existing assertion is kept, and the file passes.
- [ ] `test_ontology_repository_caching_and_refresh` is deleted from `backend/packages/services/tests/test_repository.py`, because `test_get_ontology_singleton_and_refresh` in `backend/packages/nlp/tests/test_ontology.py` already covers that caching.
- [ ] With no `backend/.env`, `ROOT_DIR` and `AGENT_BASE_URL` unset, and no model files, `pnpm run test:backend` and `pnpm run lint:backend` exit 0. `backend/packages/ml/tests/test_agent.py` uses `monkeypatch` to set `config.agent_model` to `"test"`. The ruff error in `services/domain/topic/worker.py` is fixed by removing the unused `as session` binding and keeping the session open around `read_topics`.

## Out of scope

- Coverage for behavior that has no tests today. Each package gets its own coverage story.
- Changes to `lang3s.nlp.training` beyond what these criteria require.
- Frontend code and gate configuration (workflow.env, scripts/, lint, type, and dependency-check config).
- Moving model files or changing where models are loaded from, other than the `root_dir` default.
- Adding `__init__.py` files to existing namespace folders.
