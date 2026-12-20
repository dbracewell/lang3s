status: approved
approved_by: David Bracewell
approved_hash: fc182871b4ad749e088dd3c8cb27023fe66d38741651c48b6002a5ccf090432c

# 143-coref-fastcoref-plugin Add fastcoref as a pluggable neural coreference backend
Depends on: none

## User story
As an NLP developer, I want to use `fastcoref` (`F-coref` or `LingMess`) as a pluggable backend for the `neural` stage of `HybridCorefPipeline`, so that I can get higher-quality nominal and alias cluster merges while keeping the deterministic sieves, `CorefState` agreement guards, and Hobbs pronoun pass.

## Acceptance criteria
- [ ] `fastcoref` is added as an optional dependency (not required when running the default `FastCorefRanker` or deterministic-only stages), and importing `lang3s.nlp.pipeline.coref` does not import `fastcoref` or `torch` until a `fastcoref` backend is constructed.
- [ ] A new neural backend adapter accepts pre-tokenized document words (`[t.content for t in document.text.tokens]`, `is_split_into_words=True`) and maps returned cluster spans to `SieveMention` indices by exact `(start, end)` span, falling back to head token index (`mention.head.start`).
- [ ] The `fastcoref` pass skips pronouns (left to `hobbs_pronoun_pass`) and mentions flagged by `ambiguous_surname`, only merges singleton non-pronoun mentions into compatible clusters, and enforces every `CorefState.can_merge` constraint (gender, number, animacy, incompatible persons, and i-within-i).
- [ ] `HybridCorefPipeline` accepts a pluggable neural pass backend (existing `FastCorefRanker` or a `fastcoref` backend selecting `biu-nlp/f-coref` or `biu-nlp/lingmess-coref` by configuration or argument), keeping `FastCorefRanker` behavior unchanged when no `fastcoref` backend is selected.
- [ ] If the `fastcoref` backend is requested when the optional `fastcoref` package is not installed, loading raises a clear error naming the missing optional extra/package instead of a raw `ModuleNotFoundError`.
- [ ] Unit tests with a fake `fastcoref` model (no model downloads, no GPU, no real `fastcoref` import required) verify token-to-mention alignment (exact and head fallback), skipping pronouns and ambiguous surnames, singleton-only merging, `CorefState.can_merge` blocking, and the missing-package error.

## Out of scope
- Removing, replacing, or retraining `FastCorefRanker` or modifying `train_coref_ranker.py`.
- Adding `Maverick` or any non-MIT licensed model.
- Changing the deterministic sieves, Hobbs pass, or cluster naming logic.
- Automatically downloading model weights during unit tests or changing the production default backend before evaluation (story 144).
