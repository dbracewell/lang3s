# E9 Knowledge Base and Cross-Document Coreference (Wave 1)

## Goal
Build an automated Knowledge Base (KB) that resolves entity mentions across documents into unified KB entities, links every resolved mention back to its `kb_id` (surfaced directly on `TextAnnotation` in document views), and lets users explore and roll up everything known about an entity across the corpus—scaling incrementally to 500,000+ documents without full rebuilds on ingest.

## Current behaviour (why this epic exists)
- In-document coreference links mentions within a single document via `Metadata.COREF`, and `TextAnnotationModel` stores mentions per document.
- There is no cross-document entity resolution, no canonical KB entity table, and no way to roll up mentions, documents, events, or co-occurrences for the same real-world entity across documents (or across surface aliases like "Apple" and "Apple Inc.").
- The ontology does not indicate which entity branches belong in a KB versus non-referential value types (dates, numbers, money).

## Target design
- **Ontology-controlled inclusion:** An inheritable boolean property `includeInKb` on ontology nodes controls which entity branches enter the KB, so admins can adjust scope in the Ontology Editor.
- **Post-annotation & incremental:** Cross-document resolution runs after an annotation job finishes (serialized, no parallel-worker races) and processes only the newly added documents. Candidate lookup uses DB-indexed lexical/surname/acronym blocking (`kb_entity_aliases`) plus HNSW vector search (`kb_entities.embedding`), updating matched entities in O(1) via `cluster_count` and `type_counts`. Full rebuilds run only on explicit admin request or full-corpus reannotation.
- **Ontology compatibility & majority typing:** Cross-doc linking requires `Ontology.is_compatible(profile_type, candidate_type)`. Each KB entity stores `type_counts` across linked clusters and sets its canonical `ontology_id` by majority vote.
- **Separate link table, hydrated `TextAnnotation.kb_id`:** Mention-to-KB links live in `kb_entity_mentions` (mirroring `sentence_topics`) to avoid write amplification on the hash-partitioned `text_annotations` table. `TextAnnotation` gains a typed `kb_id: int | None` field hydrated on read by `TextRepository.get_document()`.
- **In-doc coref stays immutable:** If two non-coreferential in-doc clusters resolve to the same `kb_entity_id`, both clusters' mentions link to that `kb_entity_id` in `kb_entity_mentions` without mutating `Metadata.COREF`, keeping in-doc coref reversible.
- **Incremental analytics snapshots:** `kb/mentions` is appended per job (`job-{id}`), while the compact `kb/entities` summary table is swapped atomically on publish.

## Stories (in order)
- 158-ontology-kb-eligibility: inheritable `includeInKb` property in `entity_ontology.json`, migration backfill, and `Ontology.is_kb_eligible()`.
- 159-crossdoc-coref-engine: pure `lang3s.nlp` cross-document coreference engine (cluster profiling, multi-key blocking, ontology-compatible scoring, incremental resolution).
- 160-kb-schema-and-repository: `kb_entities`, `kb_entity_aliases`, `kb_entity_mentions` tables, `KBRepository`, `delete_all_documents` cleanup, and `TextAnnotation.kb_id` hydration.
- 161-kb-post-annotation-and-rebuild: incremental post-annotation KB resolution in `on_annotation_job_complete`, partial reannotation update, and admin `POST /kb/rebuild` job.
- 162-kb-api: `GET /kb/entities` and `GET /kb/entities/{kb_id}` endpoints (profile, aliases, documents, sentences, co-occurrences, events) plus frontend client codegen.
- 163-kb-analytics-snapshots: per-job `kb/mentions` + atomic `kb/entities` Parquet snapshots and KB-level analytics rollup.
- 164-kb-explorer-ui: KB Explorer page, KB Entity Profile page, and clickable `kb_id` links in the Document Viewer.

## Decisions (2026-12-22)
- Topics remain separate from the ontology; the KB links entities to curated ontology types.
- Post-annotation incremental resolution was chosen over online resolution inside parallel `annotation_worker` processes.
- In-doc coref is never mutated by cross-doc KB linking.
- Wave 1 focuses on automated KB construction, API, analytics rollup, and read-only UI; human curation (merge/split/pin/edit) is deferred to Wave 2.

## Out of scope
- Manual KB editing, merging, splitting, or pinning entities in the UI (Wave 2).
- LLM-based disambiguation for borderline pairs (can be layered onto the scorer in a follow-up).
- External knowledge base linking (Wikidata / Wikipedia).
