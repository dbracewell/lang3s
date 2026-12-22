status: approved
approved_by: David Bracewell
approved_hash: 754eb2b4b5fad34fb96cae488cf0731b202bd66e038af445552b87faece14a38

# 160 KB database schema, repository, and TextAnnotation kb_id hydration
Depends on: 159-crossdoc-coref-engine

## User story
As a developer and analyst, I want Knowledge Base entities, aliases, and mention links stored in Postgres with indexed blocking lookups and `kb_id` hydrated onto `TextAnnotation` when reading a document, so that KB resolution scales incrementally to 500,000+ documents without mutating `text_annotations`.

## Acceptance criteria
- [ ] An Alembic migration creates three tables in Postgres:
  - `kb_entities` (`id`, `canonical_name` with PGroonga FTS index, `normalized_name` indexed, `ontology_id` FK to `ontology.id` with `ON DELETE SET NULL`, `ontology_path`, `type_counts` JSONB, `aliases` JSONB, `embedding` `HALFVEC` with HNSW cosine index, `cluster_count`, `mention_count`, `document_count`, `created_at`, `updated_at`).
  - `kb_entity_aliases` (`id`, `kb_entity_id` FK `ON DELETE CASCADE`, `normalized_alias`, `blocking_key` B-tree indexed, unique on `(kb_entity_id, blocking_key)`).
  - `kb_entity_mentions` (`annotation_id` PK FK to `text_annotations.id` `ON DELETE CASCADE`, `document_id` FK to `documents.id` `ON DELETE CASCADE` indexed, `kb_entity_id` FK to `kb_entities.id` `ON DELETE CASCADE` indexed, `confidence` float).
- [ ] `TextAnnotation` in `lang3s.nlp.schema.text` defines an optional `kb_id: int | None = None` field, and `TextRepository.get_document()` populates `kb_id` on every linked annotation via one indexed query on `kb_entity_mentions` filtered by `document_id`. Unlinked annotations return `kb_id=None`.
- [ ] `KBRepository` in `lang3s.services.domain.kb` provides indexed candidate lookup by `blocking_key IN (...)` against `kb_entity_aliases` and top-K cosine similarity against `kb_entities.embedding` (excluding NaN / zero vectors as in `TopicRepository`), without loading the full `kb_entities` table into memory.
- [ ] `KBRepository` provides transactional incremental upsert of new/updated KB entities, their blocking keys in `kb_entity_aliases`, and bulk insert of `kb_entity_mentions` for a batch of documents, updating `cluster_count`, `mention_count`, `document_count`, `type_counts`, `ontology_id`, and `embedding` in O(1) per touched entity.
- [ ] `KBRepository` supports removing a set of document IDs from the KB (deleting their `kb_entity_mentions` rows, decrementing affected `kb_entities` counts, and pruning KB entities whose `mention_count` drops to 0) so partial reannotation stays incremental.
- [ ] `TextRepository.delete_all_documents()` deletes `kb_entity_mentions`, `kb_entity_aliases`, and `kb_entities` in the same transaction as documents and topics.
- [ ] Repository and integration tests verify migration/models, blocking + HNSW lookup, incremental upsert and majority-type updates, document `kb_id` hydration, partial document removal, and `delete_all_documents()` cleanup.

## Out of scope
- Wiring KB resolution into `annotation.py` workers (story 161).
- HTTP endpoints under `/kb` (story 162) and analytics Parquet snapshots (story 163).
