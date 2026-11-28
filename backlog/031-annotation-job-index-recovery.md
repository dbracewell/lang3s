status: approved
approved_by: David Bracewell
approved_hash: 7c3711db300238855e9d420640233dd54825e50925fedc238fc3cb6f1956e32c

# 031-annotation-job-index-recovery Vector indexes come back after any annotation job ends, and cancelled jobs stop
Depends on: none

## User story
As a Lang3s user, I want semantic search to stay fast after an annotation job is cancelled, deleted or abandoned, and I want a cancelled job to stop processing, so that one bad job doesn't leave the database slow or keep working after I cancel it.

## Acceptance criteria
- [ ] When an annotation job is cancelled, the worker stops processing its remaining batches and recreates the HNSW indexes on `text_annotations` if no other job still has them dropped.
- [ ] When an annotation job is deleted while running, the same happens.
- [ ] When an annotation job receives no batch for a configurable idle timeout (default 30 minutes, from `lang3s.core.config`), the worker marks it failed, removes it from `active_jobs`, and recreates the indexes if no other job is active.
- [ ] When the annotation worker starts, it recreates any missing HNSW index if no annotation job is running.
- [ ] Batches for a cancelled job that arrive later are skipped, logged once, and not counted as completed or failed.
- [ ] Services tests cover each criterion above with the database and Redis mocked.

## Out of scope
- Changing the HNSW index definitions.
- Resuming a cancelled job.
