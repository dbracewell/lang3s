status: approved
approved_by: David Bracewell
approved_hash: acb6222cba379bb78e5079143bf4cd18dabf738887674de326c83a8245bdde0e

# 167 KB canonical name selection, generic NP filtering, and interrogative mention exclusion
Depends on: 166-kb-pronoun-filtering-gender-and-person-sieves

## User story
As an analyst browsing the Knowledge Base, I want canonical entity names to be clean, high-frequency proper names rather than long descriptive noun phrases, generic common-noun mentions excluded from cross-document aliases and blocking keys, and interrogative phrases like "How many people" excluded from coreference entity stamping so that KB entities are accurate, readable, and free of snowball clusters.

## Acceptance criteria
- [ ] In-doc coreference mention extraction (`sieve_mentions.py`) flags multi-word interrogative/WH noun phrases (e.g., spans beginning with `WDT`/`WP`/`WP$`/`WRB` such as `"How many people"`, `"Which company"`, `"What country"`) as `is_non_referring` so `HybridCorefPipeline` does not create entity annotations over interrogative phrases.
- [ ] `extract_doc_entity_profiles` excludes generic/descriptive common-noun phrases (e.g., leading determiners/possessives/quantifiers/interrogatives such as `"the company"`, `"his party leader"`, `"a New Labour government"`, `"its troubled European operations"`, `"how many people"`, possessive phrases containing `'s`, and lowercase-only common-noun mentions) from cross-doc `aliases` and `blocking_keys` (while keeping those mentions linked via `mention_ids` when they belong to a cluster with at least one proper-name alias), and skips clusters that have no proper-name/non-generic alias.
- [ ] `DocEntityProfile`, `KBCandidate`, `KBEntityModel` (via Alembic migration revising `0011_add_kb_entity_genders`), and `KBRepository` persist per-alias occurrence counts (`alias_counts: dict[str, int]`) and accumulate them across merges.
- [ ] `select_canonical_name` uses alias counts and proper-name quality rather than longest-string-wins: it prefers frequent clean proper names (preferring untitled forms like `"Gordon Brown"` over `"Chancellor Gordon Brown"` / `"Mr Brown"` and full names like `"Gordon Brown"` over bare surnames `"Brown"`, while penalizing possessives `'s`, leading determiners/possessives, lowercase common-noun phrases, and overly long descriptive NPs).
- [ ] Cross-document resolution no longer merges unrelated proper entities through shared generic NPs (e.g., `"Microsoft"` + `"the company"` and `"eBay"` + `"the company"` remain separate KB entities).
- [ ] Unit tests cover interrogative NP `is_non_referring` handling in coref, generic-NP filtering and cluster skipping in `extract_doc_entity_profiles`, frequency-aware `select_canonical_name`, prevention of generic-NP snowball merges in `CrossDocResolver`, Alembic single-head migration validation, and lightweight import hygiene.

## Out of scope
- Manual UI editing/renaming of KB canonical names (Wave 2).
- Retroactive re-annotation of already stored documents (KB rebuild applies the new filtering and canonical naming to stored documents directly).
