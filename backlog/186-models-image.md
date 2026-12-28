status: approved
approved_by: David Bracewell
approved_hash: 25118217c7796558f332d86bd43e5af165984366b6935fd1d4b01fb8f2080ac1

# 186-models-image Versioned models image
Depends on: none

## User story
As an operator, I want the models delivered as their own image so that Lang3s works after install and app upgrades do not download them again.

## Context
The embedding model and the `event_trigger` and `phrase_chunk` adapters exist only in the maintainer's filestore, so CI cannot build this image. GLiNER and f-coref come from Hugging Face. GLiNER also needs the configuration and tokenizer files of `BAAI/bge-small-en-v1.5`; without them the worker cannot start offline. The app also saves its topic reducer in the same `models` directory. The epic lists the embedding model's training data; MS MARCO is offered for non-commercial research only.

## Acceptance criteria
- [ ] A script the maintainer runs builds the image from a given filestore directory and a models version. It stops with the missing file's name if one is absent.
- [ ] The image holds only the embedding model, the two adapters, GLiNER with the `BAAI/bge-small-en-v1.5` files it needs, and f-coref, with Hugging Face models pinned to a revision. Backups, archives, local LLM files and training caches are left out.
- [ ] The image lists each file's checksum, and each model's source and license. For the custom models it also lists the base model and the Hugging Face training datasets with their licenses, and says that the models are not covered by the code's GPL license. The build stops if any of these entries is missing.
- [ ] Run against an empty volume, the container copies the models, checks them and exits 0. Run again with the same version, it copies nothing.
- [ ] With a newer version it replaces the model files and leaves other files, including the topic reducer and analytics data, as they were.
- [ ] If the copy is interrupted or a checksum does not match, it exits 1, and the next run repairs the volume.
- [ ] With the volume filled and no network access, a document goes through the whole annotation pipeline.
- [ ] The image can be pulled on amd64 and arm64.

## Out of scope
- Retraining or shrinking any model.
- Recomputing stored embeddings when the embedding model changes.
