status: approved
approved_by: David Bracewell
approved_hash: 07054de4caf4c4fefc7a48962a203774724c254422fe1a2f72112a2802cec9e6

# 145-coref-default-fcoref Make fastcoref required and use f-coref as the default neural backend
Depends on: 144-coref-eval-ablation

## User story
As an NLP developer, I want `fastcoref` to be a required dependency of `lang3s-nlp` and `biu-nlp/f-coref` to be the default neural backend in `HybridCorefPipeline`, so that production coreference resolution automatically gets the higher nominal alias and precision-trap recall gains measured in story 144 without requiring a separately trained `coref.pt` checkpoint.

## Acceptance criteria
- [ ] `fastcoref>=2.1.6` is moved from `[project.optional-dependencies]` to `[project.dependencies]` in `backend/packages/nlp/pyproject.toml` (with `backend/uv.lock` updated), and `lang3s-nlp` installs it by default without an extra flag.
- [ ] `HybridCorefPipeline.load(device=..., stages=..., path=...)` defaults to loading `FastCorefBackend.load(model_name="biu-nlp/f-coref", device=device)` when no explicit ranker checkpoint `path` is passed and `"neural"` is in `stages`.
- [ ] Passing an explicit `path` to `HybridCorefPipeline.load(path=...)` or `fastcoref_model=...` still loads that ranker checkpoint or `fastcoref` model (`biu-nlp/f-coref` or `biu-nlp/lingmess-coref`) respectively, and omitting `"neural"` from `stages` skips loading any neural model.
- [ ] Importing `lang3s.nlp.pipeline.coref` and `lang3s.nlp.pipeline.coref.sieve_fastcoref` still loads neither `fastcoref` nor `torch` until a backend is loaded.
- [ ] `coref-eval` includes the default `hybrid` profile running `biu-nlp/f-coref` when `coref.pt` is absent, while still supporting explicit `--checkpoint NAME=PATH` and `--neural BACKEND` overrides.
- [ ] Unit tests (with fake `fastcoref` models, no downloads, no GPU) verify the default `HybridCorefPipeline.load()` path loads `biu-nlp/f-coref`, explicit `path` and `fastcoref_model` overrides, skipping neural load when `"neural"` is omitted from `stages`, and `transformers>=5` shim behavior.

## Out of scope
- Removing `FastCorefRanker`, `train_coref_ranker.py`, or the ability to load legacy `coref.pt` checkpoints explicitly via `path=...`.
- Switching the default backend to `biu-nlp/lingmess-coref` (remains selectable via `fastcoref_model` / `--neural lingmess`).
- Changing the deterministic sieves, Hobbs pass, cluster naming, or `CorefState.can_merge` rules.
- Downloading model weights during unit tests.
