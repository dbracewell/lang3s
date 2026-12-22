status: approved
approved_by: David Bracewell
approved_hash: 5e98260d49ac46d1ecd3eb114680e9ba01c798f43d5738d0ef71d7a9ada06890

# 166 KB pronoun cluster filtering, gender persistence, and person sieve constraints
Depends on: 160-kb-schema-and-repository, 161-kb-post-annotation-and-rebuild

## User story
As an analyst browsing the Knowledge Base, I want pronoun-only clusters excluded from the KB and cross-document entity resolution to enforce gender and person-name sieve constraints so that pronouns do not pollute the KB and distinct people sharing a surname are not merged into a single entity.

## Acceptance criteria
- [ ] `extract_doc_entity_profiles` skips clusters that contain no non-pronoun surface form (pronoun-only clusters never produce a `DocEntityProfile` or KB entity), while pronouns coreferent with a named entity cluster remain linked as mentions of that entity.
- [ ] In-doc coreference (`hybrid.py`) persists the cluster's inferred gender set (e.g., `Masc`/`Fem`/`Neut`) on entity annotation metadata, and `extract_doc_entity_profiles` reads that metadata with a fallback to `title_gender` and `GenderLexicon` so existing documents without re-annotation still carry gender into `DocEntityProfile`.
- [ ] `kb_entities` persists entity gender metadata (via Alembic migration + `KBEntityModel`/`KBCandidate`/`KBRepository`), narrowing compatible gender sets on merge using the same semantics as in-doc `sieve_state.py`.
- [ ] `CrossDocResolver.score_pair` applies deterministic hard vetoes (returning `0.0`) before weighted scoring: disjoint non-empty gender sets (`Masc` vs `Fem`), `Person` entities with the same surname and conflicting given names or middle initials (e.g., `"John Smith"` vs `"Jane Smith"`, `"George W. Bush"` vs `"George H. W. Bush"`, while still allowing compatible initials/sub-names like `"J. Smith"` ↔ `"John Smith"` and `"John Kennedy"` ↔ `"John F. Kennedy"`), and multi-token `Person` entities with zero overlapping non-title name tokens.
- [ ] Bare-surname aliases (e.g., `"Smith"`) do not override full-name incompatibility checks in `_max_lexical_similarity` when both profile and candidate have multi-token `Person` names.
- [ ] Unit tests cover pronoun-only cluster skipping, gender persistence and lexicon fallback, gender clash veto, same-surname/different-given-name and middle-initial vetoes, compatible initial/sub-name merging, and Alembic single-head migration validation.

## Out of scope
- Retroactive re-annotation of already stored documents (fallback lexicon/title gender handles existing documents on KB rebuild).
- Cross-document nickname dictionaries beyond initial/prefix matching (e.g., `"Bob"` ↔ `"Robert"`).
