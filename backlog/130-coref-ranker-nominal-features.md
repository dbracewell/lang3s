status: approved
approved_by: David Bracewell
approved_hash: 5c696d4bd9a2fbbac03e56717f720f84269c9c3f5ebbe64a716df93fd7a876a0

# 130-coref-ranker-nominal-features Give FastCorefRanker the mention features nominal anaphors need
Depends on: 129-coref-ranker-hybrid-alignment, 116-real-world-coref-benchmark-suite

## User story
As an NLP developer, I want `FastCorefRanker` to see determiner type, number, a nominal semantic class, the head word's own embedding, and a per-mention no-antecedent score, so that the neural stage can tell an anaphoric `"the company"` from a discourse-new `"a company"` and link nominals to compatible entities, measured against the story 129 baseline.

## Acceptance criteria
- [ ] `create_coref_mention` adds a determiner class index (proper, definite, demonstrative, possessive, indefinite, bare, unknown) read from the head's dependents (English rules, `unknown` for other languages) and a number index (`Sing`, `Plur`, unknown) separate from `gender_idx`. `"the company"`, `"this company"`, `"its company"`, `"a company"`, `"companies"` and `"Acme"` each get the expected classes.
- [ ] A bundled `nominal_classes.txt` next to `group_nouns.txt` maps single-word WordNet 3.0 noun lemmas to `person`, `organization`, `geo_political_entity`, `location`, `facility` or `product` by the first noun sense's hypernym closure. Its header records the source, license, anchor synsets and the exact regeneration command, and `NOTICE` mentions it. WordNet is not used at runtime. A non-entity mention whose head lemma is listed gets that class as its `ner_idx` (`"the company"` is `organization`, `"the city"` is `geo_political_entity`); entity mentions keep their NER type.
- [ ] Each mention feature carries its head token's embedding next to the span mean, and the scorer input includes head-to-head similarity. Cluster-enriched candidate features use the canonical mention's head embedding.
- [ ] The no-antecedent score is computed per anaphor by a small scorer over the anaphor's features instead of the single `dummy_score` parameter. The neural pass merges only when a candidate's score beats that anaphor's own no-antecedent score.
- [ ] The checkpoint records `"feature_version": 2` with the new dimensions, and `HybridCorefPipeline.load` builds the matching model. A checkpoint without `feature_version` loads with the legacy features and constant `dummy_score`, unchanged, both in `HybridCorefPipeline` and in `InDocumentCoref`. A version-2 checkpoint given to `InDocumentCoref` logs a warning and is refused.
- [ ] Unit tests cover each feature on hand-built documents, the `nominal_classes.txt` lookup with an in-memory list, the per-mention no-antecedent score with a small in-memory ranker, and loading both checkpoint versions, without model downloads or a GPU. The story 116 benchmark reports CoNLL F1 overall and for `nominal_alias` and `precision_trap` for the 129 and 130 checkpoints.

## Out of scope
- Changing the training example format, alignment or distance definition (story 129).
- New corpora or re-annotation.
- Metaphorical or multi-word nominal classes that WordNet first senses miss (`"the tech giant"` relies on embeddings, not `nominal_classes.txt`).
- Producing and publishing the retrained `coref.pt`, which is a manual run after merge.
