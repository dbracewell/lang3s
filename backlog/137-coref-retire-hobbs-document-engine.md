status: approved
approved_by: David Bracewell
approved_hash: 415308093cdb50a32e04cd745fbb478b1f509f8380da842604061510e488144c

# 137-coref-retire-hobbs-document-engine Test quoted speech through the hybrid pipeline and remove the Hobbs document engine
Depends on: 136-coref-retire-indoc-engine

## User story
As an NLP developer, I want the quoted- and direct-speech coreference tests to run against the hybrid pipeline that ships, and the unused document-level Hobbs engine they currently exercise removed, so that a passing quote test means production handles that quote.

## Acceptance criteria
- [ ] Every scenario that is now asserted through `HobbsCoref().perform_coref` or `resolve_document_pronouns` (in `test_quoted_speech_coref.py`, `test_quoted_speaker_isolation.py`, `test_quoted_addressee.py`, `test_quote_attribution_forms.py`, `test_unquoted_direct_speech.py` and `test_hobbs_coref.py`) is asserted through `HybridCorefPipeline.run` as cluster membership. Checks that are only about who speaks a quote may instead assert through `find_speech_contexts` or `find_attributed_quotes`.
- [ ] Any ported scenario the hybrid pipeline fails is either fixed in the hybrid passes, or deleted and listed with its reason in the pull request. No ported test is marked skip or xfail.
- [ ] `perform_coref`, `resolve_document_pronouns`, `_link_quoted_pronouns`, `get_hobbs_coref_model`, `_quote_link`, `_mention_np` and `_follow_antecedent_chain` are not defined or referenced anywhere under `backend/packages`.
- [ ] The rest of `_hobbs.py` moves to a public module `lang3s.nlp.pipeline.coref.hobbs`, directly in the package folder. There `HobbsCoref` is renamed `HobbsResolver`, and `_hobbs.py` no longer exists.
- [ ] The story 116 benchmark gates pass with no new trap violations.

## Out of scope
- Splitting `hobbs.py` further (for example moving the mention-feature tables to their own module).
- Changing quote attribution rules in `_quotes.py` or `_direct_speech.py`, except where a fix under the second criterion needs it.
- Narrowing the package's `__init__` (story 138).
