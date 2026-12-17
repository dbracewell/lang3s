status: approved
approved_by: David Bracewell
approved_hash: 26a98ed139215023e01c2e617040e390075bde28034e2e5b281e18dae511b7ad

# 113-cluster-aware-hobbs-and-speaker-pass Integrate speaker/discourse pass and cluster-aware Hobbs pronoun resolution
Depends on: 112-sieve-head-match-passes

## User story
As an NLP developer, I want the speaker/discourse pass and Hobbs' syntactic pronoun resolver to operate directly on `CorefState` clusters, so that pronouns validate against merged cluster attributes and propagate gender back to earlier mentions.

## Acceptance criteria
- [ ] A Speaker and Discourse pass reuses `find_speech_contexts` from `_quotes.py` and `_direct_speech.py` to merge quoted or unquoted direct-speech `I`, `me`, `my`, `mine`, and `myself` into the speaker's cluster, merge quoted `you`, `your`, `yours`, and `yourself` into the addressee's cluster, leave unaddressed quoted `you` unlinked, and isolate distinct speakers.
- [ ] A Cluster-Aware Hobbs pass runs Hobbs Steps 1-9, Chomsky Binding Conditions A, B, and C, relative-pronoun binding, and grammatical role salience against `CorefState` cluster compatibility and `GenderLexicon` features.
- [ ] When a quote's speaker is a pronoun (`Boris Johnson arrived late. "I am sorry," he said.`), `he` and `I` resolve into `Boris Johnson`'s cluster with canonical mention `Boris Johnson`.
- [ ] Resolving a gendered pronoun into a gender-unknown cluster (`Dr. Patel entered the room. She reviewed the chart.`) updates the cluster's gender (`{"Fem"}`), blocking later mismatched pronouns (`he`).
- [ ] Pronouns whose syntactic antecedent is an alias (`Boris Johnson, the prime minister, spoke. The prime minister said he was ready.`) join the cluster whose canonical mention is `Boris Johnson`.
- [ ] Existing Hobbs and quoted-speech test suites (`test_hobbs_coref.py`, `test_quoted_speech_coref.py`, `test_quoted_speaker_isolation.py`, `test_quote_attribution_forms.py`, `test_unquoted_direct_speech.py`, `test_quoted_addressee.py`) continue to pass.

## Out of scope
- Neural semantic ranker integration and `coref_pipeline_step` switchover (story 114).
- CoNLL evaluation metrics and benchmark datasets (stories 115 and 116).
