status: approved
approved_by: David Bracewell
approved_hash: 4b521db81ad396678da2db6f989a3cf0641b3128a86dbfe89399438b606cb3dd

# 116-real-world-coref-benchmark-suite Create multi-genre real-world coreference benchmark and quality gates
Depends on: 115-coref-conll-evaluation-metrics

## User story
As an NLP developer, I want a curated multi-genre real-world coreference benchmark suite and CLI evaluator, so that coreference quality across Hobbs, Stanford Sieve, and Hybrid stages is continuously judged and protected against regressions.

## Acceptance criteria
- [ ] A gold-annotated JSON fixture at `backend/packages/nlp/tests/fixtures/coref_benchmark.json` provides at least 15 realistic multi-sentence and multi-paragraph documents spanning five genres: political news, business and M&A reporting, narrative dialogue, technical prose, and adversarial precision traps.
- [ ] Gold annotations include phenomenon tags and explicit negative-pair precision traps (`John Smith` vs `Mary Smith`, `North Korea` vs `South Korea`, `US` vs `us`, pleonastic `it`, and unattributed quotes).
- [ ] A CLI entry point accepts `--dataset PATH` (benchmark JSON or external `.v4_gold_conll` files), runs selectable profiles (`hobbs`, `sieve`, `sieve+hobbs`, and `hybrid` when `coref.pt` is present), and prints the CoNLL F1 table plus top false-merge and false-split error clusters.
- [ ] A deterministic pytest suite at `backend/packages/nlp/tests/test_coref_benchmark.py` runs inside `pnpm test` with no GPU or network downloads, verifying gold token-span alignment against spaCy parses.
- [ ] Benchmark tests assert that `sieve+hobbs` beats `hobbs` alone on CoNLL F1, achieves CoNLL F1 of at least 0.70 across the benchmark corpus, and triggers zero false merges on precision-trap negative pairs.
- [ ] A neural-stage benchmark test (using a deterministic stub ranker when `coref.pt` is absent) verifies the neural pass links lexically dissimilar nominal aliases (`Apple` with `the tech giant`) and improves recall over `sieve+hobbs` with zero precision-trap regressions.

## Out of scope
- Downloading or committing OntoNotes 5.0 corpora into the repository.
- Automated hyperparameter tuning of ranker thresholds on the benchmark test split.
