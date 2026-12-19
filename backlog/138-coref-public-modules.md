status: approved
approved_by: David Bracewell
approved_hash: 3ae9d0e5f7e99c64d2126bb2b65130f9a328227f78cd3a9e8bdfe1f5cca9dcd6

# 138-coref-public-modules Narrow the coref package API and separate its evaluation tooling
Depends on: 137-coref-retire-hobbs-document-engine

## User story
As a developer, I want `lang3s.nlp.pipeline.coref` to follow the repo's heavy-package convention (public modules, no heavy re-exports) and keep its evaluation tooling in its own subpackage, so that importing coref does not load torch or the spaCy pipeline, and editing the benchmark does not invalidate cached training features.

## Acceptance criteria
- [ ] In a fresh interpreter, `import lang3s.nlp.pipeline.coref` adds neither `torch` nor `lang3s.nlp.pipeline.spacy` to `sys.modules`.
- [ ] No module in the coref package starts with an underscore except `__init__.py`. Every runtime module sits directly in the package folder (for example `_sieve_state.py` becomes `sieve_state.py`).
- [ ] `__init__.py` re-exports no names that load torch, numpy or spaCy. `main.py`, `lang3s.services.apps.annotation`, `coref_benchmark.py` and `lang3s.training.coref` import from the public modules.
- [ ] The benchmark, CoNLL metrics and corpus evaluation code live in the subpackage `lang3s.nlp.pipeline.coref.eval`. The `python -m lang3s.nlp` coref evaluation command accepts the same arguments and prints the same report.
- [ ] A training test shows that `feature_fingerprint()` changes when a runtime coref module (for example `sieve_state.py`) changes, and stays the same when a module under `eval/` changes.
- [ ] The existing tests pass with only import paths changed, and the story 116 benchmark gates still pass with no new trap violations.

## Out of scope
- Any change to coreference behavior.
- Splitting `hobbs.py`, pulling the writer out of `hybrid.py`, or turning the stage order into data.
- Making `feature_fingerprint()` recursive. Runtime modules stay at the top level of the package instead.
