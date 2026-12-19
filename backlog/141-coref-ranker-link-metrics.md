status: approved
approved_by: David Bracewell
approved_hash: 6a168f75d5e2a0db2e760334acc488ced82cc9ee2a7a905ce7bd00ea8f7d4ab9

# 141-coref-ranker-link-metrics Measure the coref ranker by its links, and calibrate when it may merge
Depends on: none

## User story
As an NLP developer, I want the ranker trainer to report link precision, recall and F1 against an "always no antecedent" baseline, keep the epoch with the best link F1, and record a merge threshold calibrated on dev, so that a checkpoint that links mostly wrongly is visible and is never used to merge. Today 97.9% of dev anaphors have no antecedent: a model that never links scores 0.979 accuracy and beats the current checkpoint (0.978), which links 3 of 126 real antecedents and is right 3 times in 16.

## Acceptance criteria
- [ ] `.metrics.json` reports, overall and per anaphor kind (`entity`, `nominal`): the anaphor count, the share whose gold answer is no antecedent, the accuracy of always answering no antecedent, and link precision, recall and F1. A link is an anaphor whose best candidate beats its no-antecedent score by more than the merge threshold. It is correct when that candidate is in the gold set. Recall is over anaphors with a gold antecedent among their candidates.
- [ ] After each epoch, the trainer chooses on dev the lowest margin threshold whose link precision is at least `--target-precision` (default 0.8), and computes link F1 at that threshold. The epoch whose link F1 is highest is the one saved. `.metrics.json` records each epoch's threshold and link F1, and the saved epoch.
- [ ] The checkpoint records `merge_threshold`: the saved epoch's threshold, or `null` when no threshold on any epoch reaches the target precision.
- [ ] `neural_semantic_pass` merges only when the best candidate beats the no-antecedent score by more than the checkpoint's `merge_threshold`, using 0 for a checkpoint without the key. `HybridCorefPipeline.load` logs a warning and drops the `neural` stage when `merge_threshold` is `null`.
- [ ] Unit tests with a small in-memory ranker and hand-built examples (no model downloads, no GPU) cover each metric, threshold selection including the `null` case, best-epoch selection, the margin rule in the neural pass, and dropping the stage.

## Out of scope
- Changing the training examples, loss or class balance (story 142).
- Producing and publishing a retrained `coref.pt`, which is a manual run after merge.
