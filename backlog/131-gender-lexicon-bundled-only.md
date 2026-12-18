status: approved
approved_by: David Bracewell
approved_hash: 78872ff2a02e87c423c00c1000e81fd9d614f94816f90443ccbbe9ed383f0293

# 131-gender-lexicon-bundled-only Load the gender lexicon only from the bundled data file
Depends on: none

## User story
As an NLP developer, I want `GenderLexicon` to load only the bundled `gender_data.json.gz`, so that coreference output, benchmark scores, and training feature caches depend on reviewed, committed data and never on a local file in `config.models_dir`.

## Acceptance criteria
- [ ] `GenderLexicon` loads only the bundled `gender_data.json.gz`, or the explicit `data` payload when one is given, and its loader has no code path that reads `config.models_dir`.
- [ ] Malformed-count tests (NaN, infinite, negative, and boolean counts) run against an explicit `GenderLexicon(data=...)` payload and show that malformed entries give no answer while valid entries in the same payload still resolve.
- [ ] `feature_fingerprint()` in `lang3s.training.coref.feature_cache` hashes the bundled `gender_data.json.gz` and nothing from `config.models_dir` for gender data, and its digest changes when the bundled `gender_data.json.gz` changes.
- [ ] No code, test, or documentation in the `nlp` or `training` packages references a `config.models_dir` gender data path, including the `GenderLexicon` docstrings, the `feature_cache` docstring, and `backend/packages/training/README.md`.
- [ ] The gender data override tests are removed, and coref, benchmark, and training tests pass, including the story 116 `sieve+hobbs` CoNLL F1 gate.

## Out of scope
- Regenerating or replacing the bundled `gender_data.json.gz` (a separate story, which must keep the story 116 benchmark gates passing).
- Changes to `build_gender_data` or the gender data format.
- Other `config.models_dir` assets (`coref.pt`, NER models).
