status: approved
approved_by: David Bracewell
approved_hash: f1418a09c14055f58ea34308ec3ff0141f6141eafc60f19f534bf9de06b67edb

# 163 incremental KB analytics snapshots and entity rollup
Depends on: 161-kb-post-annotation-and-rebuild

## User story
As an analyst, I want Knowledge Base mentions and entities published incrementally to the analytics Parquet snapshots so that entity counts and co-occurrence analytics can roll up mentions by `kb_entity_id` across aliases and documents without re-exporting existing documents.

## Acceptance criteria
- [ ] `lang3s.services.domain.analytics.snapshots` defines `KB_ENTITY_SCHEMA` (`kb_entity_id`, `canonical_name`, `ontology_path`) and `KB_MENTION_SCHEMA` (`annotation_id`, `document_id`, `sentence_id`, `kb_entity_id`), stored under the active generation as per-job append-only files `kb/mentions/job-{id}/*.parquet` and an atomically swapped symlink `kb/entities` pointing to `.kb-entities-{uuid}/` (matching the atomic symlink pattern of `topics`).
- [ ] After incremental post-annotation KB resolution succeeds in `on_annotation_job_complete`, only the newly resolved job's `kb_entity_mentions` rows are written to `kb/mentions/job-{id}/`, and `kb/entities` is atomically refreshed under `ANALYTICS_LOCK_KEY`. Existing jobs' `kb/mentions` files are not rewritten.
- [ ] Full analytics rebuild (`run_rebuild`) and full KB rebuild (`KBRebuild`) write both `kb/mentions` and `kb/entities` for the corpus in batches and swap them atomically.
- [ ] Analytics queries (`entity_counts` and `entity_cooccurrence`, or a `group_by="kb"` mode on them) can join `annotations` with `kb/mentions` and `kb/entities` on `annotation_id` so mentions of the same KB entity (across surface aliases and coreferring mentions) roll up under one `kb_entity_id` and `canonical_name`, while falling back gracefully when a generation has no `kb/` directory yet.
- [ ] `GET /analytics/entity_counts` and `GET /analytics/entity_cooccurrence` accept an optional `use_kb: bool = False` query parameter (rejected if invalid) and return KB-rolled-up results (including optional `kb_id` on count items) when `use_kb=True`.
- [ ] Tests cover per-job `kb/mentions` append, atomic `kb/entities` swap, full rebuild export, DuckDB/Ibis rollup across aliases (e.g., `"Apple"` and `"Apple Inc."` rolling into one row), and graceful fallback when `kb/` is absent.

## Out of scope
- Replacing default non-KB entity counts (existing `use_kb=False` behavior remains unchanged).
- Frontend analytics chart changes beyond regenerated client types.
