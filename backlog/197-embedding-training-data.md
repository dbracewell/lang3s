status: approved
approved_by: David Bracewell
approved_hash: 6dd26f00d6ba15e9ce124409765d7a01e617a6640107a997a29207144b45e13f

# 197-embedding-training-data Open training data for the embedding model
Depends on: 196-remove-search-head

## User story
As a maintainer, I want to build the embedding model's training data from openly licensed text in English, Spanish and Japanese so that the trained model can be published.

## Context
The current data is TED talk translations (CC BY-NC-ND) and all-nli. It holds 1.56 million texts, 23% of them Japanese and almost none Spanish. Training needs only varied text, because the teacher model supplies the target vectors. The scripts in `training/embedding/` import modules that no longer exist, and a failed download only prints a warning.

Sources: Wikipedia (CC BY-SA), Wikinews (CC BY or CC BY-SA), Tatoeba (CC BY 2.0) and all-nli (SNLI is CC BY-SA 4.0, MultiNLI is mixed).

## Acceptance criteria
- [ ] One command in the `lang3s.training` CLI builds the data from the sources above. TED talks and MS MARCO are not used.
- [ ] Each of the three languages makes up at least 25% of the texts, and the command prints the count for each language and source.
- [ ] Texts are unique and within configured length limits. A held-out part shares no text with the training part.
- [ ] If a source cannot be loaded or gives no texts, the command exits 1, names the source and writes no data file.
- [ ] Beside the data it writes a manifest with each source's name, pinned revision or dump date, license and text count, and the teacher model's name, revision and license.
- [ ] The same sources, settings and seed give the same texts in the same order.

## Out of scope
- Training the model (198-retrain-embedding-model).
- Committing the data to the repository.
- Changing the teacher model.
