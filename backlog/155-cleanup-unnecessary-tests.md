status: approved
approved_by: David Bracewell
approved_hash: d1b6e9692d2b266814209a6cebbe9a42025d9ce9be6598bdf87ab10dae533d06

# 155 remove unnecessary tests and trim brittle or redundant suites
Depends on: 154-update-tdd-workflow-test-hygiene

## User story
As a developer, I want unnecessary tombstone, prose-policing, brittle source-grepping, trivial, and duplicate tests removed or trimmed so that the test suite is faster, easier to maintain, and fails only on real regressions.

## Acceptance criteria
- [ ] The 19 unnecessary backend test files are deleted:
  - `backend/packages/repo/tests/`: `test_no_gender_data_override.py`, `test_agents_module_convention.py`, `test_backend_conventions_doc.py`, `test_proxy_env_config.py`, `test_dependabot_patched_versions.py`, `test_auth_migrate_script.py`
  - `backend/packages/nlp/tests/`: `test_coref_indoc_retired.py`, `test_coref_hobbs_module.py`
  - `backend/packages/services/tests/`: `test_analytics_remove_cooccurrence.py`, `test_analytics_remove_legacy_counts.py`, `test_no_private_core_schema_imports.py`, `test_models.py`, `test_annotation_pipeline_steps.py`, `test_analytics_corpus_layout.py`
  - `backend/packages/core/tests/`: `test_redis_lock.py`, `test_schema_exports.py`, `test_analytics_rebuild_config.py`
  - `backend/packages/ml/tests/`: `test_agent.py`
  - `backend/packages/training/tests/`: `test_build_frames.py`
- [ ] The 10 unnecessary frontend test files are deleted: `frontend/src/lib/features/ontology/no-stubs.test.ts`, `frontend/src/lib/features/analytics/no-annotation-endpoints.test.ts`, `frontend/src/lib/features/common/navigation.test.ts`, `frontend/src/routes/api/stream/server.test.ts`, `frontend/src/lib/features/analytics/counts-page.test.ts`, `frontend/src/lib/features/documents/documents-page.test.ts`, `frontend/src/routes/(main)/pages-error-text.test.ts`, `frontend/src/lib/features/documents/delete-all-codegen.test.ts`, `frontend/src/lib/features/jobs/codegen.test.ts`, and `frontend/src/env-dir.test.ts`.
- [ ] Brittle repo, config, and env-prose test files are trimmed to their behavioral checks only: `test_ci_workflow.py` (keep Playwright version script tests and CI security guards), `test_unified_env_file.py` (remove README prose parsers, tombstones, and config snapshots), `test_db_push_scripts.py`, `test_db_seed_scripts.py`, `test_db_update_scripts.py`, `test_db_nuke_scripts.py` (keep `db:nuke` `--yes` forwarding), `test_system_key_config.py` (keep CI throwaway-secret script tests), `frontend/src/env-example.test.ts` (keep `src/env.ts` runtime schema validation), and `frontend/src/system-key-env.test.ts` (keep Stryker-required `src/env.ts` declaration tests).
- [ ] Overlapping suites are deduplicated and consolidated without losing behavioral coverage: frontend and backend role/permission tests (`permissions.test.ts`, `role-permissions.test.ts`, `role-permissions-parity.test.ts`, `auth.test.ts`, `test_permissions.py`); duplicated lazy-import and layout tests (`test_db_lazy_import.py`, `test_topic_reset_lazy_import.py`, `test_analytics_lazy_import.py`, `test_coref_package_layout.py`, `test_pipeline_light_imports.py`, `test_cluster_light_imports.py`, `test_lazy_import.py`, `test_topic_package_lazy_import.py`); overlapping `core` config tests; `ml` focal-loss, adapter, and reducer tests; and duplicate spaCy benchmark and quote-coref tests in `training` and `nlp`.
- [ ] Remaining targeted low-value checks are pruned from otherwise valuable files: source-text/AST/comment-grepping tests (`test_analytics_runner.py`, `test_topic_worker.py`, `test_topic_repository.py`, `test_sentence_topics.py`, `test_parallel_worker_failures.py`, `test_online_clusterer.py`, `test_topic_model_lifecycle.py`, `test_coref_nominal_classes.py`, `test_gender_lexicon.py`, `test_online_reducer_safe_format.py`, `test_build_wiki_bio_corpus.py`, `test_build_wikinews_coref.py`, `test_mutate_script.py`), post-Story-081 fake `_counts()` tests in `test_analytics_source_column.py`, catalog prose mirrors in `test_file_format_catalog.py`, single-test tombstones, and redundant frontend harness/assertion blocks (`auth-signup.test.ts`, `auth-api-key-permissions.test.ts`, `errors.test.ts`, `sse-client.svelte.test.ts`).
- [ ] No production source files are modified, Stryker-required frontend constant tests (`constants.test.ts`, `analytics/schemas.test.ts`, and `system-key-env.test.ts` declaration checks) are preserved, and `pnpm test`, `pnpm run lint`, and `pnpm run typecheck` all exit 0.

## Out of scope
- Modifying any production backend or frontend code.
- Changing any quality gate scripts or configuration (`scripts/`, `.importlinter`, `tach.toml`, `.dependency-cruiser.cjs`, `stryker.config.mjs`).
- Removing genuinely behavioral, security, ML/NLP, or Svelte component tests.
