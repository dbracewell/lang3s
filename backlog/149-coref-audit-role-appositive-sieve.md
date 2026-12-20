status: approved
approved_by: David Bracewell
approved_hash: 74413e2acb30465a716933354f72dd61230311d4a5e767c6e28cd62cf9c56fe4

# 149 coref audit role appositive sieve
Depends on: 148-coref-prefer-entity-mentions

## User story
As a maintainer of the coreference pipeline, I want to audit whether `role_appositive_match` in `sieve_precise.py` is still reachable and useful after Story 148 filtered head-covering broad NPs out of `extract_sieve_mentions`, so that dead or redundant sieve code is simplified or retired without regressing coreference quality.

## Acceptance criteria
- [ ] Evaluate `role_appositive_match` reachability on real documents, including cases where both an outer title-plus-name entity and an inner `PERSON` entity exist or where no inner entity covers the head token.
- [ ] If `role_appositive_match` has no remaining reachable production cases that improve benchmark metrics, remove it from `run_sieve_stage` and `sieve_precise.py` along with its obsolete unit tests and package layout references; otherwise add end-to-end tests through `extract_sieve_mentions` covering the reachable cases.
- [ ] Running the coref evaluation benchmark before and after the change shows no regression in CoNLL F1.
- [ ] All deterministic quality gates (`pnpm test`, `pnpm run lint`, and `pnpm run typecheck`) pass.

## Out of scope
- Changes to the `extract_sieve_mentions` filtering rules introduced in Story 148.
- Changes to `backend/packages/nlp/src/lang3s/nlp/utils/constituent_tree.py`.
- Changing `cluster_naming.py` or frontend document-view rendering.
