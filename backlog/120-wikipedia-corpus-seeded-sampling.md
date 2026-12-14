status: approved
approved_by: David Bracewell
approved_hash: 86160a70252d02d6d42b3cd51d4b01aaf7b677d4624c7a70971b680999b0e16a

# 120-wikipedia-corpus-seeded-sampling Sample Wikipedia biographies reproducibly across the whole dump
Depends on: 117-wikipedia-biography-corpus

## User story
As an NLP developer, I want the Wikipedia biography corpus command to sample articles reproducibly across the whole dump, so that a word-limited corpus represents all of Wikipedia instead of only the articles with the oldest IDs.

## Acceptance criteria
- [ ] `build_wiki_bio_corpus` accepts `--sample-rate R` (default `1.0`) and `--seed S` (default `0`), keeping an article only when a SHA-256 hash of the seed and the article title maps below `R`, so the same seed and rate select the same titles regardless of stream order.
- [ ] With the default `--sample-rate 1.0`, output is byte-identical to the current command for the same input rows.
- [ ] Two runs with the same seed and rate over the same rows write identical output, and different seeds select different subsets of titles.
- [ ] Sampling is applied before biography detection, and `articles` in `PATH.meta.json` counts every row read, while new `sampled`, `sample_rate`, and `seed` fields record the sampling.
- [ ] `--sample-rate` outside `(0, 1]` and non-integer `--seed` exit with an argparse error before any download.
- [ ] Offline unit tests in `backend/packages/training/tests/` verify selection determinism, rate behavior, metadata, and argument validation with a fake dataset loader.

## Out of scope
- Streaming shuffle buffers or random access into the dataset.
- Changes to biography detection or paragraph filtering.
- Committing generated corpora to the repository.
