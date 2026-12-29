status: approved
approved_by: David Bracewell
approved_hash: 33498e21e417cea04701c53279cab3f05325d72eac03af6fbff47ee35c501ab7

# 200-retrain-phrase-chunk Retrain and compare the phrase chunker
Depends on: 199-phrase-chunk-training-data

## User story
As a maintainer, I want to retrain the `phrase_chunk` adapter on open data and compare it with the current one so that I can publish it knowing what changes for users.

## Context
Event extraction and the sentence trees used by coreference read the phrase chunks. GUM labels do not follow CoNLL-2000 exactly, so the current adapter's score on GUM understates it. The effect on coreference and events matters more than the chunk score. The current coreference benchmark does not run the adapters.

## Acceptance criteria
- [ ] One command in the `lang3s.training` CLI trains the adapter from the 199 data and writes a directory that works as `phrase_chunk` without renaming files. More training files can be added, and they are used only for training.
- [ ] The directory lists the base model and every training source with its license.
- [ ] A second command scores two adapter directories on the 199 test file and prints precision, recall and F1 for each label side by side.
- [ ] That command also prints the coreference benchmark scores with each adapter and without one.
- [ ] For a given text file, that command prints how many extracted events differ between the two adapters, with examples.
- [ ] Neither command overwrites an existing directory. It exits 1 and names the directory.

## Out of scope
- Replacing the adapter in use. The maintainer does that after reading the comparison.
- Changing the adapter's architecture, event extraction or coreference.
- Retraining `event_trigger`.
