status: approved
approved_by: David Bracewell
approved_hash: bcbe2fe736a928d8d24b8bc89b70b11001416a211c05ecad7edd91af6a738dfd

# 144-coref-eval-ablation Add neural backend ablation to coref-eval
Depends on: 143-coref-fastcoref-plugin

## User story
As an NLP developer, I want `coref-eval` to run an ablation across the deterministic baseline, `FastCorefRanker` checkpoint(s), and pluggable `fastcoref` backends (`f-coref`, `lingmess`) on the same annotated documents, so that I can compare CoNLL F1, per-phenomenon F1, precision-trap violations, delta vs baseline, and runtime before choosing a production backend.

## Acceptance criteria
- [ ] `coref-eval` supports repeatable `--neural BACKEND` options (e.g. `f-coref`, `lingmess`, `none`) alongside `--profile` and `--checkpoint NAME=PATH`, running each requested method as a distinct profile (for example `hybrid:f-coref`, `hybrid:lingmess`) over deep copies of the same pre-coref annotated documents.
- [ ] The output table reports MUC, B3, CEAF-e, CoNLL F1, the CoNLL F1 delta relative to the `sieve+hobbs` baseline (when present in the run), precision-trap violation count, and elapsed wall-clock seconds per profile.
- [ ] `coref-eval` prints the per-phenomenon CoNLL F1 table (`ComparisonReport.format_phenomenon_table()`) so changes in `nominal_alias` and `precision_trap` are directly visible across methods.
- [ ] When `--json-out PATH` is passed, `coref-eval` writes the full ablation metrics, deltas, trap counts, and timings as structured JSON to `PATH`.
- [ ] Passing an unknown `--neural` backend fails with a non-zero exit code listing the valid choices; requesting a `fastcoref` backend when the optional dependency is missing fails with a clear `ClickException` naming the missing package while leaving other profiles testable without it.
- [ ] Unit tests with fake documents and fake neural backends (no model downloads, no GPU) verify the ablation profile matrix, delta-vs-baseline math, timing fields, phenomenon table output, `--json-out` schema, and invalid/missing backend errors.

## Out of scope
- Changing `MUC`, `B3`, `CEAF-e`, or `CoNLL F1` scoring formulas in `conll_metrics.py`.
- Adding offline silver-corpus generation or distillation scripts to `backend/packages/training`.
- Changing the default runtime backend of `HybridCorefPipeline`.
