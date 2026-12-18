status: approved
approved_by: David Bracewell
approved_hash: 7be18561c2e71bbd2adc6f966adbef9065bf320e40fd3d06136a26ec40070719

# 114-hybrid-coref-orchestrator Unify Stanford Sieve, neural ranker, and Hobbs into HybridCorefPipeline
Depends on: 113-cluster-aware-hobbs-and-speaker-pass

## User story
As a Lang3s analyst, I want a unified hybrid coreference pipeline combining deterministic sieves, the neural semantic ranker, and Hobbs' pronoun resolution, so that nominal aliases, syntactic pronouns, and quoted speakers reinforce one another without precision regressions.

## Acceptance criteria
- [ ] `HybridCorefPipeline` executes precision-ranked passes over one shared `CorefState`: Speaker/Discourse, Stanford deterministic nominal sieves, Neural semantic ranker (`FastCorefRanker`), and Cluster-Aware Hobbs pronouns.
- [ ] The neural semantic pass scores only remaining unlinked nominal and entity clusters using cluster-enriched features to bridge lexically dissimilar aliases (`"Apple"` with `"the tech giant"`), while obeying `CorefState` compatibility guards and never breaking earlier sieve links.
- [ ] `HybridCorefPipeline` accepts a configurable `stages` collection (any non-empty subset of `("sieve", "neural", "hobbs")`, defaulting to all three; unknown or empty stages raise `ValueError`) for deterministic ablations.
- [ ] When `config.models_dir / "coref.pt"` is missing, loading logs a warning and degrades cleanly to deterministic stages (`sieve` and `hobbs`) without crashing.
- [ ] A single finalization pass selects each cluster's canonical mention, creates missing `ENTITY` annotations, stamps `Metadata.COREF` and `Metadata.COREF_TEXT` on entity and pronoun annotations, and clears `document.text` caches; `coref_pipeline_step` delegates to `HybridCorefPipeline` while preserving its signature, warmup hook, and lazy-import checks.
- [ ] Unit and integration tests cover stage ordering, mocked neural alias linking, missing-checkpoint fallback, stage selection, and `coref_pipeline_step`.

## Out of scope
- Retraining `FastCorefRanker` weights (`coref.pt`).
- Cross-document coreference or entity linking to external knowledge bases.
- CoNLL scoring metrics and benchmark fixtures (stories 115 and 116).
