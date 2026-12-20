status: approved
approved_by: David Bracewell
approved_hash: c4db5157cbb3bca6ebb74f0a842aaacf9ddc06e6fb734504bb422ace0a115cc4

# 148 coref prefer entity mentions over coordinated and broad NPs
Depends on: none

## User story
As a user reading documents in the app, I want coreference mention extraction to prefer identified entity spans over broader syntactic noun phrases and split coordinated noun phrases into individual conjuncts so that coref does not produce overly long or merged entity annotations like `Dennis Bergkamp and Jose Antonio Reyes` or `Gunners boss Arsene Wenger`.

## Acceptance criteria
- [ ] In `extract_sieve_mentions`, a constituent tree `NP` node with `is_coordinated=True` is excluded unless a coreferent entity annotation matches its exact `(start, end)` span; its individual conjunct `NP` children remain extracted as separate mentions.
- [ ] In `extract_sieve_mentions`, a constituent tree `NP` node without an exact matching entity annotation is excluded when its span strictly contains a coreferent entity annotation whose span covers the `NP`'s head token (`entity.start <= head.start < entity.end`), leaving the inner entity mention in place (for example `Gunners boss Arsene Wenger` with entity `Arsene Wenger` keeps only `Arsene Wenger`).
- [ ] A constituent tree `NP` node that strictly contains an entity annotation not covering its head token (for example modifier `Acme` in `The Acme board` or possessive `his` in `his sister`) is kept alongside the inner entity mention.
- [ ] Non-coreferent entity types (such as `DATE`, `TIME`, `CARDINAL`, `MONEY`, `ORDINAL`, `QUANTITY`, `PERCENT`) do not cause an enclosing `NP` node to be dropped.
- [ ] Existing `role_appositive_match` tests in `backend/packages/nlp/tests/test_sieve_precise_constructs.py` that assume both the untrimmed title+name `NP` (`Prime Minister Boris Johnson`) and the inner proper-name entity (`Boris Johnson`) appear together in `CorefState` are updated to reflect the filtered mention extraction.
- [ ] Running `HybridCorefPipeline` on a document with coordinated NPs or a head-covering entity inside a broader NP creates no `coref@...` `ENTITY` annotation for the excluded coordinated or broad span.

## Out of scope
- Long `ENTITY` spans produced by the event extraction pipeline.
- Changes to `backend/packages/nlp/src/lang3s/nlp/utils/constituent_tree.py`.
- Adding words (such as `"boss"`) to `TITLES` in `backend/packages/nlp/src/lang3s/nlp/language/en.py`.
- Changing `cluster_naming.py` or frontend document-view rendering.
