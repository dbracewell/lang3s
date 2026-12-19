status: approved
approved_by: David Bracewell
approved_hash: d07815752316c823b76afed39d639a2002ddcd16ba922f76b1c3c066d71273da

# 135-coref-ranker-module Give the coref ranker one public module shared by training and inference
Depends on: none

## User story
As an NLP developer, I want the neural coref ranker, its checkpoint loader and the candidate-pair helpers that training uses to live in one public module, so that training and inference load and feed the ranker through the same code, and the unused `InDocumentCoref` engine can be removed without breaking training.

## Acceptance criteria
- [ ] A public module `lang3s.nlp.pipeline.coref.ranker` defines `FastCorefRanker`, `create_coref_mention`, `MASK_SCORE`, `GENDER_ANIMACY_MAP`, `is_ranker_mention`, `candidate_start`, `CandidatePairs`, `build_candidate_pairs` and `load_ranker`. `_coref_ranker.py` no longer exists, and `_indoc_coref.py` no longer defines the four pair helpers (it may import them).
- [ ] `load_ranker(path, device)` returns `None` when `path` does not exist. Otherwise it returns a `FastCorefRanker` in eval mode, built from the checkpoint's `embedding_dim`, `hidden_dim`, `max_distance_bins` and `model_state_dict`. `HybridCorefPipeline.load` and `InDocumentCoref.load_coref_model` both load through it. With no checkpoint, `HybridCorefPipeline.load` still logs a warning and runs only the deterministic stages.
- [ ] The ranker's feature keys (`pos_idx`, `ner_idx`, `gender_idx`) are defined once in `ranker`, and both `build_candidate_pairs` and `neural_semantic_pass` use that constant.
- [ ] `lang3s.training.coref` imports these names from `lang3s.nlp.pipeline.coref.ranker`. The training test that checks a written checkpoint loads it with `load_ranker`, and `load_ranker` gives the same scores on a fixed batch as the in-memory ranker that wrote it (small ranker, no model download, no GPU).
- [ ] The `train_coref_ranker` module docstring names `load_ranker` as the reader of its checkpoint keys, not `InDocumentCoref.load_coref_model`.
- [ ] The existing coref and training tests pass, with only import paths changed, and the story 116 benchmark gates still pass with no new trap violations.

## Out of scope
- Changing how candidate pairs are built or scored, or the train/serve example mismatch (story 129).
- Deleting `InDocumentCoref` (story 136).
- Renaming any other coref module.
