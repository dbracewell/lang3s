status: approved
approved_by: David Bracewell
approved_hash: 34071dd0ad7029eb96660fba9fed4ec7ec7798eb03db4c7a423952ee4041f6b5

# 159 cross-document coreference engine
Depends on: 158-ontology-kb-eligibility

## User story
As an NLP developer, I want a standalone cross-document coreference engine in `lang3s.nlp` that extracts document-level entity profiles, generates candidates via blocking, and scores ontology-compatible pairs so that entity mentions across documents can be incrementally resolved into Knowledge Base entities.

## Acceptance criteria
- [ ] `lang3s.nlp.pipeline.kb` provides `extract_doc_entity_profiles(doc: Document, ontology: Ontology) -> list[DocEntityProfile]` that groups KB-eligible annotations (`ontology.is_kb_eligible`) by their in-doc coref cluster. Each `DocEntityProfile` carries `document_id`, `canonical_name`, `aliases` (non-pronoun surface forms), `ontology_path`, `mention_ids` (all annotation IDs in the cluster, including coreferring pronouns), and a normalized mean `embedding` computed from the cluster's mention/sentence embeddings. Non-eligible annotations are excluded.
- [ ] A blocking key generator produces normalized keys for any surface form: normalized full name (lowercased, stripped punctuation, honorifics, leading `the`, and common corporate suffixes such as `inc`, `llc`, `ltd`, `corp`), surname/head-token keys for multi-word names, and acronym keys (e.g., `"United Nations"` -> `"un"`).
- [ ] `CrossDocResolver` scores `(DocEntityProfile, KBCandidate)` pairs using a weighted combination of lexical name/alias similarity, `Ontology.compatibility_score()`, and embedding cosine similarity, and strictly rejects any pair where `Ontology.is_compatible(profile.ontology_path, candidate.ontology_path)` is `False`.
- [ ] Given a batch of `DocEntityProfile`s and a candidate-lookup callback (blocking keys + embedding ANN), `CrossDocResolver.resolve(...)` links each profile to its highest-scoring compatible candidate at or above a configurable similarity threshold, or creates a new KB entity when no candidate qualifies. Profiles in the same batch can also link to newly created KB entities from earlier in the batch.
- [ ] When a profile links to a KB entity, the resolver updates the entity's `type_counts`, sets its canonical `ontology_path` to the majority type (breaking ties deterministically by deeper/more specific path then alphabetical order), updates its weighted-mean `embedding` using `cluster_count`, merges new `aliases`, and selects a canonical display name preferring full proper names over surnames or acronyms.
- [ ] Two non-coreferential clusters in the same document that resolve to the same KB entity both emit links to that KB entity without modifying any `TextAnnotation` or `Metadata.COREF` on the input `Document`.
- [ ] Unit tests cover cluster profiling (including pronoun inclusion), acronym and surname blocking, homonym separation via context embeddings, incompatible ontology rejection, majority ontology type updates, and same-document non-coref clusters resolving to one KB entity without mutating in-doc coref.

## Out of scope
- Postgres tables, SQLAlchemy repositories, or Redis workers (stories 160 and 161).
- LLM-based disambiguation or manual merge/split operations.
