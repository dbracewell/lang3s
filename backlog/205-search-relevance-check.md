status: approved
approved_by: David Bracewell
approved_hash: 520af1690722a5f5f3e30f84be1bbf7cde110c48cacdd04cb4bcb3df234efcf0

# 205-search-relevance-check Measure how good search is
Depends on: 204-sentence-search-api

## User story
As a maintainer, I want to measure keyword, semantic and hybrid search on questions with known answers so that I choose the search settings from numbers instead of guesses.

## Context
Part of E12. MIRACL (Apache 2.0) has questions with judged passages in English, Spanish and Japanese. Its full collections have millions of passages, so a fixed sample is used. Scores on a sample are higher than on the full collection: they compare settings with each other, not with published results.

The numbers decide three things: the keyword tokenizer, the minimum similarity, and whether a search head is worth training. Users type short lower-case fragments such as "british prime minister", and it was never measured whether the main model handles those badly.

The commands belong in `lang3s.services`, because they run its search code and `lang3s.training` must not import it.

## Acceptance criteria
- [ ] One command builds a sample per language from a pinned MIRACL revision: the questions, all their judged passages, and randomly chosen other passages. The same seed gives the same sample.
- [ ] A second command loads the sample into a separate, temporary database and scores `keyword`, `semantic` and `hybrid` with the same search code as the API. It never writes to the database in `DATABASE_URL`.
- [ ] It prints nDCG@10 and recall@100 per language and mode.
- [ ] It scores each question twice: as written, and in lower case without punctuation or question words. The difference is shown per language and mode.
- [ ] It scores `keyword` and `hybrid` with the current tokenizer and with at least one word-based tokenizer.
- [ ] For a range of minimum similarities, it prints the share of relevant and of irrelevant passages that are kept.
- [ ] The results, and the choice made for each of the three decisions, are recorded in `backlog/epics/E12-hybrid-search.md`.

## Out of scope
- Changing the index or the default settings. If the numbers call for it, that is a separate story.
- Training a search head.
- Running the measurement in CI.
