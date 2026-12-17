status: approved
approved_by: David Bracewell
approved_hash: 8bf4216e4f6055bd995bca5146d7783fc9108275b83cccdadb3ffe6493f90035

# 111-sieve-precise-constructs Implement Stanford precise-constructs sieve passes
Depends on: 110-sieve-mention-cluster-core

## User story
As an NLP developer, I want deterministic Stanford sieves for appositives, predicate nominatives, role appositives, acronyms, and demonyms, so that structurally explicit entity aliases link with high precision.

## Acceptance criteria
- [ ] The Appositive sieve merges nominal appositives (`appos` dependency or comma-delimited apposition) such as `"Boris Johnson, the prime minister,"`.
- [ ] The Predicate Nominative sieve merges copular subject-complement pairs (`"Boris Johnson is the prime minister."`), and blocks negated (`"is not"`) or modal/hypothetical (`"might be"`, `"would be"`) predicates.
- [ ] The Role Appositive sieve merges a leading person role/title noun modifier with its proper-name head (`"Prime Minister Boris Johnson"`, `"CEO Tim Cook"`), while blocking inanimate or incompatible modifiers.
- [ ] The Acronym sieve matches dynamic multi-word capitalized initialisms (`"Better Business Bureau"` and `"BBB"`) as well as `language.acronym_expansions`, while guarding against short lowercase false positives.
- [ ] `Language` exposes a `demonyms` mapping (populated for English in `language/en.py`, empty in `DefaultLanugage`), and the Demonym sieve links demonyms to countries or regions (`"American"` with `"United States"`, `"British"` with `"United Kingdom"`, `"French"` with `"France"`, `"Japanese"` with `"Japan"`).
- [ ] All five passes enforce `CorefState` cluster compatibility and i-within-i constraints, and unit tests verify both positive links and negative traps without loading `coref.pt`.

## Out of scope
- Strict, proper, and relaxed head-match sieves (story 112).
- Pronoun or speaker resolution (story 113).
- Neural ranking or `coref_pipeline_step` integration (story 114).
