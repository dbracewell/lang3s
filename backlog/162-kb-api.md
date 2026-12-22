status: approved
approved_by: David Bracewell
approved_hash: 639eb5871c983259b0c89e93401c7e67086f04128cda4f42b388468ca859c236

# 162 KB browse and entity profile API
Depends on: 161-kb-post-annotation-and-rebuild

## User story
As an analyst, I want API endpoints to search, filter, and inspect Knowledge Base entities—including their ontology type, aliases, linked documents, sentences, co-occurring entities, and events—so that I can explore everything known about an entity across the corpus.

## Acceptance criteria
- [ ] `GET /kb/entities` (operation_id `kbListEntities`) returns a paginated list of KB entities with `id`, `canonical_name`, `ontology_path`, `ontology_name`, `color`, `aliases`, `mention_count`, and `document_count`. It supports query parameters: `search` (case-insensitive match on `canonical_name` and `aliases`), `nodes` (list of ontology Ltree paths filtering to those nodes and their descendants), `order_by` (`mention_count`, `document_count`, `canonical_name`; default `mention_count`), plus standard `PaginatedQuery` (`cursor`, `limit`).
- [ ] `GET /kb/entities/{kb_id}` (operation_id `kbGetEntity`) returns the entity profile: core entity fields (`id`, `canonical_name`, `ontology_path`, `ontology_name`, `color`, `aliases`, `mention_count`, `document_count`, `type_counts`), top co-occurring KB entities (by shared sentence count), recent/top linked documents (with `document_id`, `title`, and mention count in that document), and sample sentences containing mentions of the entity.
- [ ] `GET /kb/entities/{kb_id}/events` (operation_id `kbGetEntityEvents`) returns a paginated list of events where any mention linked to `kb_id` (including coreferring pronouns via `kb_entity_mentions`) appears as an event argument (`agent_id`, `patient_id`, `complement_id`, `location_id`, `time_id`), including event predicate, role, sentence content, and `document_id`.
- [ ] Invalid `nodes` paths or unknown `order_by` values return `422` (`ErrorDetail`). Requesting an unknown `kb_id` returns `404` (`NotFoundException`). Unauthenticated requests to any `/kb` endpoint return `401`.
- [ ] `GET /documents/{document_id}` returns `kb_id` on each linked `TextAnnotation` in its OpenAPI schema and runtime response.
- [ ] The frontend API client (`frontend/src/lib/clients/core/`) is regenerated so TanStack Query hooks exist for `kbListEntities`, `kbGetEntity`, `kbGetEntityEvents`, and `kbRebuild`, and `TextAnnotation` includes `kb_id`.
- [ ] Backend unit and router tests cover listing, search, ontology-subtree filtering, entity profile, event role rollup (including pronoun arguments linked through `kb_entity_mentions`), `404`, `422`, and `401`.

## Out of scope
- Mutating KB entities (rename, merge, split, edit ontology type).
- Frontend UI components (story 164).
