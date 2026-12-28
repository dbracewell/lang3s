status: approved
approved_by: David Bracewell
approved_hash: 1df5fe4e74f92a601478339492c05ed6020a58d20ebdfd56f183ecc03289bd92

# 199-phrase-chunk-training-data Open training data for the phrase chunker
Depends on: none

## User story
As a maintainer, I want phrase chunk training data built from openly licensed text so that the trained `phrase_chunk` adapter can be published.

## Context
The current adapter was trained on CoNLL-2000, which is Penn Treebank text for research use only. GUM is an English corpus with hand-checked grammar. Its annotations are CC BY 4.0, but its texts have different licenses.

Five of its text types are open: academic (CC BY), bio and voyage (CC BY-SA), interview and news (CC BY 2.5). Court texts are left out, because at least one comes from a corpus under a no-derivatives license. So is `GUM_academic_eegimaa`, whose license could not be confirmed. That leaves about 4,030 sentences.

The release is V11.1.0 (commit `72ce5ac14978a324c2fd18d49484e65292cbe316`). The maintainer has a copy, so the command takes its directory and downloads nothing.

## Acceptance criteria
- [ ] One command in the `lang3s.training` CLI reads a GUM release and writes training, validation and test files in the CoNLL format the trainer reads. It uses only the five text types above, without the excluded document, and GUM's own split by document.
- [ ] The labels are those the current adapter uses. Phrases do not overlap, a possessive `'s` starts a new `NP`, and a verb phrase covers the auxiliaries and the main verb, as in CoNLL-2000.
- [ ] The command prints the number of sentences per split and text type, and the number of phrases per label.
- [ ] If the GUM directory is incomplete or is not V11.1.0, the command exits 1, names the problem and writes nothing. It does not overwrite existing output.
- [ ] Beside the data it writes a manifest with the GUM release, the license of the annotations, and each document's source address and license.
- [ ] The same release gives the same files.

## Out of scope
- Training the adapter (200-retrain-phrase-chunk).
- Sentences labeled by an LLM (201-llm-phrase-chunk-data).
- Committing the data to the repository, and languages other than English.
