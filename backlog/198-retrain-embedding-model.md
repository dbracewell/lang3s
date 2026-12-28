status: approved
approved_by: David Bracewell
approved_hash: 801662fdc73d4db86c8aa813f98e37cd91dbb3990d88257ab1b9721d2f980927

# 198-retrain-embedding-model Retrain and compare the embedding model
Depends on: 197-embedding-training-data

## User story
As a maintainer, I want to retrain the embedding model on open data and compare it with the current one so that I can publish it knowing it is at least as good.

## Context
Scores of the current model against human ratings (Spearman x 100), with its teacher in brackets: English 81.1 (86.8), Spanish 81.0 (85.1), Japanese 75.5 (79.5), English-Spanish 68.2 (86.1).

The design stays: layers 11 and 12 are trained, a layer compresses to 384 values, and an expansion layer used only in training rebuilds the teacher's 768. The event and phrase adapters read the layers below, so those must not change.

## Acceptance criteria
- [ ] One command in the `lang3s.training` CLI trains from the 197 data and writes a directory that the embedder loads without renaming files. The expansion layer is saved outside that directory.
- [ ] After training, every weight below layer 11 is identical to the base XLM-RoBERTa model.
- [ ] The output directory lists the base model, the teacher and the training sources with their licenses.
- [ ] A second command scores any two model directories and the teacher on English, Spanish, Japanese and English-Spanish similarity, and prints them side by side.
- [ ] That command also prints, for each model, the share of sentence pairs above each configured topic similarity threshold, so that a needed threshold change is visible.
- [ ] Neither command overwrites an existing model directory. It exits 1 and names the directory.

## Out of scope
- Changing the thresholds, and recomputing embeddings already stored in a database.
- Replacing the model in use. The maintainer does that after reading the comparison.
- Changing the loss or training more layers.
