status: approved
approved_by: David Bracewell
approved_hash: 87b5624ed6b7631607bb5902f23b5d424693fa87444cd34cb4573bea68af3714

# 147-coref-remove-ranker Remove FastCorefRanker and clean up HybridCorefPipeline
Depends on: 146-coref-move-eval-to-training

## User story
As a maintainer of `lang3s-nlp` and `lang3s-training`, I want the unused `FastCorefRanker` model, its neural pass, training scripts, and checkpoint-loading code removed and `HybridCorefPipeline` cleaned up so that the codebase only maintains the `fastcoref` neural backend.

## Acceptance criteria
- [ ] `ranker.py`, `sieve_neural.py`, and `neural_examples.py` are removed from `backend/packages/nlp/src/lang3s/nlp/pipeline/coref/` (moving `run_sieve_stage` to `sieve_passes.py` so `HybridCorefPipeline.run()` keeps its sieve stage unchanged), and `train_coref_ranker.py`, `feature_cache.py`, and `link_metrics.py` are removed from `backend/packages/training/src/lang3s/training/coref/`.
- [ ] `HybridCorefPipeline` removes the `ranker` parameter, `self.ranker`, the `path` parameter on `load()`, and all `load_ranker` / `neural_semantic_pass` / `coref.pt` code and references from its docstrings and methods.
- [ ] `coref-eval` (`lang3s.training.coref.coref_benchmark`) and `eval/benchmark.py` remove `--checkpoint NAME=PATH` and all `ranker` parameters/plumbing, keeping `--neural BACKEND` (`f-coref`, `lingmess`, `none`) and the default `hybrid` profile running `biu-nlp/f-coref`.
- [ ] `lang3s.nlp.pipeline.coref` (`__init__.py`, `pipeline_step.py`, `hobbs.py`, `person_names.py`, `mention_gender.py`, `nominal_classes.py`) and `README.md` files no longer mention `FastCorefRanker`, the neural ranker, or `coref.pt`.
- [ ] Ranker-only test files are removed (`test_coref_ranker_module.py`, `test_coref_ranker_v2.py`, `test_coref_neural_examples.py`, `test_train_coref_ranker.py`, `test_coref_feature_cache.py`, `test_coref_link_metrics.py`), and remaining coref/CLI tests are updated with no references to `FastCorefRanker` or `path=`.
- [ ] `pnpm run lint`, `pnpm run typecheck`, and `pnpm run test:backend` pass with zero failures.

## Out of scope
- Changing `FastCorefBackend`, `fastcoref_neural_pass`, deterministic sieves, Hobbs resolution, cluster naming, or `CorefState.can_merge`.
- Removing `gender_data.json.gz`, `build_gender_data.py`, `nominal_classes.txt`, or `person_nouns.txt` used by the runtime sieves and Hobbs pass.
- Changing CoNLL metric formulas or the `coref_benchmark.json` fixture.
