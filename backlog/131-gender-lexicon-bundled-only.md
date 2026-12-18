status: approved
approved_by: David Bracewell
approved_hash: 55bdcef87c73533445dadadcbc273a076a602fb2b35571a1408859048688d0c4

# 131-gender-lexicon-bundled-only Load the gender lexicon only from the bundled data file
Depends on: none

## User story
As an NLP developer, I want `GenderLexicon` to load only the bundled `gender_data.json.gz`, so that coreference output, benchmark scores, and training feature caches depend on reviewed, committed data and never on a local file in `config.models_dir`.

## Acceptance criteria
- [ ] `get_gender_lexicon()` returns the bundled data unchanged when `config.models_dir` contains `gender_data.json.gz` or `gender_data.json`, and it never reads either file.
- [ ] A test with a `gender_data.json.gz` in a temporary `config.models_dir` that would change a bundled entry shows the bundled value is returned and no "Ignoring unreadable gender data override" warning is logged.
- [ ] `feature_fingerprint()` in `lang3s.training.coref.feature_cache` returns the same digest whether or not `config.models_dir` contains `gender_data.json.gz` or `gender_data.json`, and changes when the bundled `gender_data.json.gz` changes.
- [ ] The override tests in `test_gender_lexicon.py` and `test_coref_feature_cache.py` are replaced by tests of the bundled-only behavior, and no code or test in the `nlp` or `training` packages references a `config.models_dir` gender data path.
- [ ] The `GenderLexicon` module docstring and `backend/packages/training/README.md` no longer describe a `models_dir` gender data override.
- [ ] Coref and benchmark tests, including the story 116 `sieve+hobbs` CoNLL F1 gate, give the same results with and without a `gender_data.json.gz` in `config.models_dir`.

## Out of scope
- Regenerating or replacing the bundled `gender_data.json.gz` (a separate story, which must keep the story 116 benchmark gates passing).
- Changes to `build_gender_data` or the gender data format.
- Other `config.models_dir` assets (`coref.pt`, NER models).
