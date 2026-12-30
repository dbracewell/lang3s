status: approved
approved_by: David Bracewell
approved_hash: 0de31b2f1a1633a5cfb944a7988e3279a7ab84304bd15d63d76dec7e89b11e7a

# 201-llm-phrase-chunk-data LLM-labeled training data for the phrase chunker
Depends on: 200-retrain-phrase-chunk

## User story
As a maintainer, I want more phrase chunk training data labeled by an LLM so that the adapter does better than with GUM alone.

## Context
Do this only if the comparison in 200 shows that GUM alone is not good enough. The planned LLM is `Qwen3.8-27B` (Apache 2.0). The current adapter must not label text, because it was trained on research-only data. GUM's news and interview texts also come from Wikinews, so they must not leak into training.

## Acceptance criteria
- [ ] One command labels English Wikinews sentences with the configured LLM and writes them in the format of the 199 training files.
- [ ] Before labeling, it labels GUM validation sentences and prints the LLM's F1 for each label. It stops if the overall F1 is below a configured minimum.
- [ ] A sentence is kept only if its words are unchanged and its labels match those from rules applied to the spaCy parse. The command prints the number kept and the number rejected for each reason.
- [ ] No sentence from a GUM validation or test document is written.
- [ ] An interrupted run continues where it stopped. If the LLM is not configured or cannot be reached, the command exits 1 with a clear message.
- [ ] Beside the data it writes a manifest with the source, its revision and license, and the LLM's name and license.

## Out of scope
- Changing the training or comparison commands from 200.
- Using the current `phrase_chunk` adapter or CoNLL-2000 to label or check sentences.
- Languages other than English.
