status: approved
approved_by: David Bracewell
approved_hash: 73245e542c49ce05c4cc673cc8ac0c41c1aee1f0d9679c9b5c49f4c3f4ecebf6

# 127-coref-ranker-masked-gold Skip impossible mentions when training the coref ranker
Depends on: 125-coref-ranker-training, 126-wikinews-llm-coref-corpus

## User story
As an NLP developer, I want `train_coref_ranker` to leave out mentions that no model can get right, and to name sources by corpus in its metrics, so that the training loss reflects learnable signal and I can compare per-corpus dev accuracy at a glance.

## Acceptance criteria
- [ ] A training mention whose gold antecedents are all hard-masked by `FastCorefRanker` (score at or below the mask value, for example a `Masc` anaphor whose only gold antecedent is `Neut`) adds nothing to the training loss or its gradient; mentions with at least one unmasked gold antecedent, or with the dummy as gold, are trained as before.
- [ ] The number of masked training and dev mentions is logged and written to `coref.pt.metrics.json` as `masked_train_mentions` and `masked_dev_mentions`, and masked dev mentions still count as wrong in every dev accuracy figure.
- [ ] The per-epoch mean train loss is averaged over unmasked mentions only, so a run where 1% of mentions are masked reports a loss below `log(max_antecedents + 1)` for an untrained model.
- [ ] JSONL documents take their source name from the record's `source` field (Wikinews records report `wikinews`), falling back to `jsonl` when the field is missing, and `dev_accuracy_by_source` uses that name.
- [ ] Offline unit tests with hand-built examples cover a fully masked mention (zero loss contribution and zero gradient), a partly masked mention, the metrics counts, the loss average, and both source-name cases.

## Out of scope
- Changing the hard masks, `GENDER_ANIMACY_MAP`, the `FastCorefRanker` architecture, or the checkpoint schema.
- Fixing the gender lexicon or gold labels behind masked mentions.
- Hyperparameter changes and CoNLL scoring (story 115).
