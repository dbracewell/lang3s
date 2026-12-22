status: approved
approved_by: David Bracewell
approved_hash: 031e5f0c38bca1cb6e4a63e6b5c8cd2994343f3eb90a00eba1c2b554b9b7c2db

# 164 KB explorer, entity profile, and document viewer links UI
Depends on: 162-kb-api

## User story
As an analyst, I want a Knowledge Base page to browse and search entities, an entity profile page showing everything known about an entity across the corpus, and clickable links from entity annotations in the Document Viewer to their KB profile, so that I can navigate seamlessly between documents and corpus-level entity knowledge.

## Acceptance criteria
- [ ] A new feature module `frontend/src/lib/features/kb/` (respecting `.dependency-cruiser.cjs` feature boundaries and using Svelte 5 runes + generated TanStack Query hooks) provides a KB Explorer view reachable from the main navigation at `/kb`.
- [ ] The KB Explorer page (`/kb`) displays a paginated, searchable table of KB entities showing canonical name, ontology type badge (with its ontology color), aliases, mention count, and document count, with ontology branch filtering (`nodes`) and sort controls (`mention_count`, `document_count`, `canonical_name`). Clicking a row navigates to `/kb/{kb_id}`.
- [ ] The KB Entity Profile page (`/kb/[id]`) displays the entity's canonical name, ontology badge, aliases, mention and document counts, top co-occurring KB entities (clickable to their profiles), linked documents (clickable to the Document Viewer), sample sentences (sanitized via `features/common/sanitizers.ts`, never raw `{@html}`), and a paginated Events tab/section showing events where the entity is an argument.
- [ ] If the user has `kb:rebuild` permission, the KB Explorer shows a "Rebuild KB" action (with confirmation) that calls `POST /kb/rebuild` and surfaces success/conflict feedback; users without the permission do not see the button.
- [ ] In the Document Viewer (`features/documents/components/`), any `TextAnnotation` with a non-null `kb_id` renders a link or tooltip action that navigates directly to `/kb/{kb_id}`. Annotations with `kb_id === null` behave unchanged.
- [ ] Loading, empty, and error states (including `404` on `/kb/[id]`) are handled cleanly without exposing raw backend errors.
- [ ] Unit/component tests cover the KB Explorer table/filters, KB Entity Profile rendering and `404` state, permission-gated Rebuild button, and Document Viewer `kb_id` link rendering (with mutation testing passing on changed frontend files).

## Out of scope
- Inline editing, renaming, merging, or splitting KB entities in the UI (Wave 2).
- Graph/network visualization of KB entity co-occurrences.
