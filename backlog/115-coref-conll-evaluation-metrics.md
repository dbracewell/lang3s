status: approved
approved_by: David Bracewell
approved_hash: 200ff2f1b94a31828cc22a5587965e272532eaee3353456026ae9e2574fff745

# 115-coref-conll-evaluation-metrics Implement MUC, B3, CEAF-e, and CoNLL F1 coreference evaluation
Depends on: 114-hybrid-coref-orchestrator

## User story
As an NLP developer, I want pure-Python MUC, B3, CEAF-e, and CoNLL F1 coreference evaluation metrics with per-phenomenon breakdowns, so that we can quantitatively compare Hobbs, Stanford Sieve, and the full hybrid engine.

## Acceptance criteria
- [ ] An evaluation module under `lang3s.nlp.pipeline.coref` computes document-level and corpus-level micro-averaged Precision, Recall, and F1 for MUC, B3, CEAF-e (using optimal bipartite cluster alignment via Kuhn-Munkres), and CoNLL F1 (mean of MUC, B3, and CEAF-e F1).
- [ ] A cluster extractor reads predicted coreference clusters directly from a `Document`'s `Metadata.COREF` annotations, supporting exact token-span matching and an optional head-token span matching mode for diagnostics.
- [ ] Evaluating tagged benchmark documents produces per-phenomenon metrics across `pronominal`, `nominal_alias`, `appositive_prednom`, `acronym_demonym`, `quoted_speech`, `gender_disambiguation`, and `precision_trap`.
- [ ] A comparison helper runs multiple named stage profiles on the same documents and returns a structured report with formatted summary tables.
- [ ] Edge cases including empty cluster sets, singletons, identical partitions (F1 equal to 1.0), and completely disjoint partitions (F1 equal to 0.0) compute cleanly without division-by-zero errors.
- [ ] Unit tests verify MUC, B3, CEAF-e, and CoNLL F1 scores against hand-calculated reference partitions without loading `coref.pt` or requiring a GPU.

## Out of scope
- Curating the multi-genre gold benchmark dataset and CLI runner (story 116).
- External C++ or Perl scorer dependencies (`reference-coreference-scorers`).
