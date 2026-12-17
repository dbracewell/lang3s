status: approved
approved_by: David Bracewell
approved_hash: b58fc152e8401970b607d19887da4c7a1ecec3665604eb7eabd01fd2d3f88c9a

# 110-sieve-mention-cluster-core Implement Stanford sieve mention extraction, entity clusters, and exact match passes
Depends on: 109-gender-lexicon-runtime-integration

## User story
As an NLP developer, I want an entity-centric mention and cluster store with exact and relaxed exact string match sieves, so that coreference decisions accumulate and enforce cluster-level agreement across every pass.

## Acceptance criteria
- [ ] A sieve mention extractor produces ordered `SieveMention` records from `Document` entity annotations, constituent `NP` nodes, and pronouns in sentence and left-to-right breadth-first tree order, excluding `NO_COREF_ONTOLOGY_TYPES`, `NON_COREF_ENT_TYPES`, pleonastic `it`, and duplicate spans.
- [ ] A Union-Find `CorefState` and `MentionCluster` store tracks per-cluster `genders`, `numbers`, `animacies`, `ner_types`, `persons`, and `speakers`, picking the canonical mention as longest proper noun, then longest entity, then earliest mention.
- [ ] Merging clusters narrows unknown attributes via intersection and blocks hard clashes: `Masc` versus `Fem`, `Sing` versus `Plur` (except collective organizations with `they`), `animate` versus `inanimate`, incompatible distinct `Person` names, and i-within-i dominance.
- [ ] The Exact String Match sieve merges non-pronoun mentions with identical normalized text while requiring exact casing for ambiguous tokens (`US`, `IT`, `WHO`, `May`, `AM`, `PM`).
- [ ] The Relaxed Exact String Match sieve strips post-modifying relative clauses and prepositional phrases after the syntactic head and merges matching non-pronoun spans.
- [ ] Unit tests under `backend/packages/nlp/tests/` verify mention ordering, cluster attribute propagation, clash rejection, and both exact-match sieves without loading `coref.pt`.

## Out of scope
- Appositive, predicate nominative, role appositive, acronym, and demonym sieves (story 111).
- Head-match sieves (story 112) and pronoun resolution (story 113).
- Wiring into `coref_pipeline_step` (story 114).
