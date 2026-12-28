status: approved
approved_by: David Bracewell
approved_hash: c11a6bb653a14d1f58e222892965921082b431e28a9f8c98ecd7d4811b4255ce

# 196-remove-search-head Remove the unused search half of the embedding model
Depends on: none

## User story
As a maintainer, I want the embedding model without its unused search head so that nothing trained on MS MARCO is shipped.

## Context
The embedding model has two heads, `nli` and `search`. Nothing in the app asks for `search`. Its layers were trained on MS MARCO, whose terms allow "non-commercial research purposes only". They add about 58 MB to the model directory, and are held in memory by every process that loads the model.

## Acceptance criteria
- [ ] With only the main model and `nli_compressed.pt` in the model directory, the embedder loads without a warning.
- [ ] Token, word and sentence embeddings are the same as before for English, Spanish and Japanese text, including text longer than one chunk.
- [ ] If `nli_compressed.pt` is missing, loading fails with an error that names the file. Today it prints a warning and uses random weights.
- [ ] A model directory that still contains `search_layers.pt` and `search_compressed.pt` loads normally, and those files are not read.
- [ ] The MS MARCO dataset, training and test scripts are not in the repository.

## Out of scope
- Retraining the model (198-retrain-embedding-model).
- Deleting files from anyone's filestore.
