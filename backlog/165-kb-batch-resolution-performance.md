status: approved
approved_by: David Bracewell
approved_hash: cddae02da09ac6d25704daed766d42a1620980c89c3ab0064e27525f6e1e30da

# 165 optimize KB batch resolution candidate lookup and lock extension
Depends on: 161-kb-post-annotation-and-rebuild

## User story
As an operator running Knowledge Base rebuilds or large annotation jobs at 500,000+ document scale, I want KB batch resolution to chunk bulk upserts, batch candidate lookups, and use a dedicated KB batch size with periodic lock extension so that large batches do not exceed PostgreSQL's bind-parameter limit, incur N+1 database round-trips, or expire `KB_LOCK_KEY` mid-batch.

## Acceptance criteria
- [ ] Add a `kb_rebuild_batch_size` setting to `lang3s.core.config` (defaulting to a smaller value than `analytics_rebuild_batch_size`, configurable via `KB_REBUILD_BATCH_SIZE`) and use it in `resolve_job_documents` and `start_kb_rebuild`.
- [ ] `KBRepository.apply_resolution` chunks bulk upserts for `kb_entity_mentions` and `kb_entity_aliases` so each statement stays safely below PostgreSQL/`asyncpg`'s 32,767 bind-parameter limit even when a batch has >10,000 mentions or aliases.
- [ ] `resolve_documents_batch` batches blocking-key candidate lookups across all profiles in a batch (reducing N+1 blocking-key queries to a single indexed query per batch) rather than querying blocking keys once per profile.
- [ ] `KB_LOCK_KEY` is extended periodically during long-running batch resolution so a slow batch never allows the Redis lock TTL to expire before resolution completes.
- [ ] Tests verify that `kb_rebuild_batch_size` is wired from config, bulk mention and alias upserts are chunked below PostgreSQL's bind-parameter limit, blocking-key lookups are batched across multiple entity profiles in one batch, and `KB_LOCK_KEY` is extended during long batches.

## Out of scope
- Changing cross-document coreference scoring weights or thresholds (`CrossDocResolver`).
- Replacing pgvector HNSW vector search with an external vector database.
