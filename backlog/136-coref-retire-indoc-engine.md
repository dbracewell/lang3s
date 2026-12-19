status: approved
approved_by: David Bracewell
approved_hash: ad528bc6f14062f9b1cf78971a3ae0f44186d0824172ce760c2920a2c6d1061b

# 136-coref-retire-indoc-engine Remove the unused InDocumentCoref engine
Depends on: 135-coref-ranker-module

## User story
As an NLP developer, I want the legacy `InDocumentCoref` engine, which nothing in production runs, removed together with the tests that only cover it, so that the hybrid pipeline is the one nominal coreference implementation to read, test and change.

## Acceptance criteria
- [ ] `_indoc_coref.py` no longer exists. `InDocumentCoref`, `_apply_nominal_sieve`, `_extract_entity_clusters`, `_clusters_have_incompatible_persons`, `get_in_document_coref_model` and `load_coref_model` are not defined or referenced anywhere under `backend/packages`.
- [ ] `lang3s.nlp.pipeline.coref` no longer exports `InDocumentCoref`.
- [ ] Tests that only exercise deleted code are deleted: the `_apply_nominal_sieve` and `_extract_entity_clusters` cases in `test_coref_extended.py`, and the `InDocumentCoref` cases in `test_coref_ranking_helpers.py`. Their tests of live code (`create_coref_mention`, `FastCorefRanker`, the pair helpers in `ranker`) remain and pass.
- [ ] `coref_pipeline_step` output on the story 116 benchmark is unchanged: the gates pass with the same scores and no new trap violations.

## Out of scope
- `HobbsCoref` and its document-level engine (story 137).
- Moving any rule from the deleted `_apply_nominal_sieve` into the hybrid sieves. If one turns out to matter, write a separate story with a failing example.
- Training changes (stories 129 and 135).
