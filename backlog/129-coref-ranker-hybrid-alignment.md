status: approved
approved_by: David Bracewell
approved_hash: 0597eedf250fd2dbb2973c371c1c1cd3f9518330f9aa3cb51a1d62ddd6ab825a

# 129-coref-ranker-hybrid-alignment Train FastCorefRanker on the examples the hybrid neural pass scores
Depends on: 114-hybrid-coref-orchestrator, 128-coref-training-feature-cache

## User story
As an NLP developer, I want `FastCorefRanker` trained on the same anaphors, candidate clusters, features and distances that the hybrid pipeline's neural semantic pass scores at inference, so that the neural stage links nominal aliases (`"the tech giant"` with `"Apple"`) using a model that has seen such pairs instead of only entity-to-entity pairs.

## Acceptance criteria
- [ ] One shared example builder in `lang3s.nlp.pipeline.coref` takes a `CorefState` and returns each anaphor (a non-pronoun mention whose cluster is a singleton), its candidate clusters, the cluster-enriched features (canonical-mention features, member-mean embedding, cluster gender and NER filling unknowns), and a distance bucket per candidate. The bucket counts the non-pronoun mentions between the anaphor and the candidate cluster's nearest member and is capped at the last bin. `neural_semantic_pass` scores exactly what the builder returns, and a test shows the trainer and the pass produce identical tensors for one document.
- [ ] Training annotates each corpus document with the steps that run before coref at inference (tokenization, embedding, heavy tagger, NER), extracts mentions with `extract_sieve_mentions`, and runs the `sieve` stage (speaker pass and deterministic sieves) on a `CorefState`. Gold mentions align to sieve mentions by head token, including non-entity noun phrases. A candidate cluster is a gold antecedent when it holds a mention of the anaphor's gold cluster. An anaphor with no gold antecedent among its candidates is trained toward the dummy (no-antecedent) score.
- [ ] The `.metrics.json` file written next to the checkpoint reports dev antecedent accuracy separately for entity anaphors and nominal (non-entity) anaphors, along with the number of aligned and dropped gold mentions of each kind.
- [ ] The feature fingerprint also covers the span-embedding back-fill in `lang3s.nlp.pipeline.core` and the heavy tagger, and the cache entry version is increased, so cached examples in the old format are never reused.
- [ ] The checkpoint records `"example_format": "hybrid-v1"`. `HybridCorefPipeline.load` loads a checkpoint without that key but logs a warning that it was trained on legacy entity-only examples.
- [ ] Unit tests cover the shared builder (anaphor selection, candidate clusters, distance buckets), gold alignment of entity and nominal mentions, dummy targets, the metric split, and the legacy-checkpoint warning. They use a fake pipeline and a small in-memory ranker, so no model is downloaded and no GPU is needed.

## Out of scope
- New mention features for nominals (definiteness, a head-token embedding, separate number, nominal semantic classes, a per-mention anaphoricity score). These change the model's input shape and belong in their own story.
- New corpora or re-annotation. OntoGUM, WikiCoref and the WikiNews JSONL already mark noun-phrase mentions.
- Producing and publishing a retrained `coref.pt`, which is a manual run after merge.
- Removing or changing the legacy `InDocumentCoref`.
