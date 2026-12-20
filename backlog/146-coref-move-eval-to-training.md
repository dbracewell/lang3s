status: approved
approved_by: David Bracewell
approved_hash: 940223f00b475ab45f247f395b4b100cc110bb171ba1909f2a4b8c4ec26021e2

# 146-coref-move-eval-to-training Move coref eval, benchmark, and CLI tooling to lang3s-training
Depends on: 145-coref-default-fcoref

## User story
As a maintainer of `lang3s-nlp`, I want the coreference evaluation metrics, benchmark loader, ablation CLI, and their tests/fixtures moved from `lang3s-nlp` to `lang3s-training`, so that end users of `lang3s-nlp` only ship runtime coreference resolution code while training and evaluation tooling lives together in `lang3s-training`.

## Acceptance criteria
- [ ] `backend/packages/nlp/src/lang3s/nlp/pipeline/coref/eval/` (`__init__.py`, `benchmark.py`, `conll_metrics.py`, `coref_eval.py`) and `backend/packages/nlp/src/lang3s/nlp/coref_benchmark.py` are moved into `backend/packages/training/src/lang3s/training/coref/eval/` (or `lang3s.training.coref`), and `coref-eval` is removed from `lang3s.nlp.__main__` and exposed from `lang3s.training`.
- [ ] The eval tests (`test_coref_ablation.py`, `test_coref_benchmark.py`, `test_coref_benchmark_cli.py`, `test_coref_conll_metrics.py`, `test_coref_evaluation.py`) and `fixtures/coref_benchmark.json` are moved to `backend/packages/training/tests/` with updated imports.
- [ ] Existing coupled references are updated so all tests pass: `test_coref_cluster_naming.py`, `test_coref_package_layout.py` (no longer expects `eval/` under `lang3s/nlp/pipeline/coref/`), and `test_coref_feature_cache.py` (fingerprint test reflects the moved `eval/` path).
- [ ] `backend/packages/nlp/src/lang3s/nlp/` contains no imports of `lang3s.training`, `coref_benchmark`, or `pipeline.coref.eval`, and `import-linter` / `tach check-external` pass.
- [ ] `backend/packages/nlp/README.md` and `backend/packages/training/README.md` document the new module paths and `coref-eval` command invocation.
- [ ] `pnpm run lint`, `pnpm run typecheck`, and `pnpm run test:backend` pass with zero failures.

## Out of scope
- Moving `neural_examples.py`, `ranker.py`, `sieve_neural.py`, or any runtime sieve/Hobbs/cluster-naming module out of `lang3s-nlp`.
- Changing CoNLL metric formulas, ablation output formats, or benchmark fixture contents.
- Removing `FastCorefRanker` or `coref.pt` checkpoint loading from `HybridCorefPipeline`.
