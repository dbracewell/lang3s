status: approved
approved_by: David Bracewell
approved_hash: af08ebc3b0f1ecf289fe5bdda41d64cfba90f2db530cfa1129efe9ac5f6f281a

# 161 incremental post-annotation KB resolution and rebuild job
Depends on: 160-kb-schema-and-repository

## User story
As an operator, I want new annotation jobs to incrementally resolve their entities into the Knowledge Base upon completion and an admin-triggered rebuild job for full-corpus refreshes, so that the KB stays up to date automatically at 500,000+ document scale without rebuilding on every ingest.

## Acceptance criteria
- [ ] Each annotation job records the document IDs it saved (or reads only the job's newly saved documents), and `on_annotation_job_complete` in `lang3s.services.apps.annotation` runs an incremental KB resolution step serialized by a Redis lock (`KB_LOCK_KEY`) after HNSW indexes are rebuilt. Only the new job's documents are read and resolved against the existing KB.
- [ ] If the incremental KB step fails, the error is logged and the annotation job still completes without rolling back committed documents (matching the error-isolation behavior of `_finalize_topics`).
- [ ] For partial reannotation jobs (`JobType.Reannotation`), the KB step incrementally removes the reannotated documents' old `kb_entity_mentions` (decrementing/pruning affected `kb_entities`) and re-resolves only those reannotated documents rather than rebuilding the full corpus.
- [ ] A new `JobType.KBRebuild` value and `Permissions.kb.rebuild` permission are added. `POST /kb/rebuild` (operation_id `kbRebuild`) creates a `KBRebuild` job, acquires `KB_LOCK_KEY`, clears KB tables, and re-resolves all stored documents in keyset-paged batches (publishing `JOB_UPDATE` progress events, matching the `analytics` rebuild pattern).
- [ ] `POST /kb/rebuild` returns `409` (`ConflictException`) if another KB rebuild is already running, `403` if the caller lacks `Permissions.kb.rebuild`, and `401` if unauthenticated.
- [ ] Tests cover incremental post-annotation resolution (verifying previously stored documents are not re-read), failure isolation, partial reannotation incremental update, `POST /kb/rebuild` full rebuild, concurrent rebuild `409`, and `401`/`403` auth checks.

## Out of scope
- Read-only KB browse/detail endpoints (story 162).
- Publishing KB analytics Parquet snapshots (story 163).
- Manual entity merge/split endpoints.
