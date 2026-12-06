status: approved
approved_by: David Bracewell
approved_hash: 754dddcd335c67f4fec775fc6cd9223445a83bbb0995b8a8e55b5becc7a6d725

# 091-analytics-remove-legacy-counts Remove legacy analytics counts endpoint and old query code
Depends on: 090-analytics-query-metadata-values

## User story
As a Lang3s maintainer, I want to remove the superseded `GET /analytics/counts` endpoint and its legacy schema, query and repository code so that the analytics domain contains only the simplified query model.

## Acceptance criteria
- [ ] `GET /analytics/counts` and `_check_metadata_key` are removed from `analytics/router.py`, and requests to `/analytics/counts` return 404.
- [ ] Legacy query models (`CategorySpec`, `CountsQuery`, `CountItem`, `CountsResponse`, `AnalyticsUnit`, `AnalyticsShow`, `CATEGORY_UNITS`, `CATEGORY_SHOWS`, `NODE_PATH_PATTERN`, `NODE_PATH_MAX_LENGTH`, `MAX_NODES`, `NodePath`, `IMPLEMENTED_CATEGORIES`) are removed from `analytics/schemas.py`.
- [ ] Legacy query builders (`node_units`, `expand_paths`, `topic_units`, `metadata_units`, `unit_counts`) and legacy repository code (`AnalyticsRepository.counts`, `_Axis`, `_AxisPage`, `_read_sources`) are removed from `analytics/queries.py` and `analytics/repository.py`.
- [ ] Legacy counts-only test files (`test_analytics_counts.py`, `test_analytics_counts_by_category.py`, `test_analytics_metadata_categories.py`, `test_analytics_topic_category.py`, `test_analytics_node_descendants.py`, `test_analytics_show_item_parts.py`, `test_analytics_remove_annotation_endpoints.py`) are removed, and shared infrastructure tests (`test_analytics_resource_limits.py`, `test_analytics_generations.py`, `test_analytics_runner.py`, `test_analytics_corpus_layout.py`, `test_analytics_rebuild.py`, `test_analytics_snapshot_documents_sentences.py`, `test_generic_server_errors.py`) are updated to target `GET /analytics/query` or `AnalyticsRepository.query`.
- [ ] `pnpm test`, `pnpm run lint`, and `pnpm run typecheck` pass with zero errors.

## Out of scope
- Changes to snapshot, rebuild, runner, or source modules.
- Frontend updates and API client regeneration (covered in a separate follow-up story).
