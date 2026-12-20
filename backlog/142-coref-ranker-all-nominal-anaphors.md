status: approved
approved_by: David Bracewell
approved_hash: 7174103c6f11aea5fe8376cf32a4fc9f944b1b1d42b9faf2fa4c4b81ce09443d

# 142-coref-ranker-all-nominal-anaphors Train the coref ranker on every nominal anaphor, with a tunable class weight
Depends on: 141-coref-ranker-link-metrics

## User story
As an NLP developer, I want the ranker trained on every non-pronoun anaphor that has candidates, not only on those the sieves left as singletons, and I want the weight of "no antecedent" examples to be tunable, so that the model sees many more real antecedents than the roughly 2% that survive the sieves and learns when to link.

## Acceptance criteria
- [ ] For each training document, the trainer builds examples from two states: the post-sieve state, as today, and a pre-sieve state in which every mention is its own cluster. Both go through `iter_anaphor_examples`, so the features, candidates and distance buckets are built the same way.
- [ ] Dev evaluation, threshold calibration and best-epoch selection (story 141) use only post-sieve dev examples, which is what the neural pass scores at inference.
- [ ] `--no-antecedent-weight W` (default 1.0) multiplies the loss of each training anaphor whose gold answer is no antecedent by `W`. `.metrics.json` records `W`.
- [ ] `.metrics.json` reports the training anaphor count, and how many of them have a gold antecedent, separately for pre-sieve and post-sieve examples.
- [ ] The feature cache entry version is increased, so cached post-sieve-only examples are never reused.
- [ ] Unit tests with a fake pipeline and a small in-memory ranker (no model downloads, no GPU) show that a mention the sieves merged appears as a pre-sieve anaphor with a gold antecedent, that `W` scales only the no-antecedent losses, and that dev metrics ignore pre-sieve examples.

## Out of scope
- Oversampling or mixup. Revisit oversampling only if tuning `W` cannot reach story 141's target precision with useful recall.
- New features or corpora.
- Producing the retrained `coref.pt` and comparing its dev link precision, recall and F1 with the story 141 baseline. That is a manual run reported in the pull request.
