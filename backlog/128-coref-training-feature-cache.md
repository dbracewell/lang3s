status: approved
approved_by: David Bracewell
approved_hash: f2217e7091d97517fdb4d513faba9411695305a8f302a8393deb059ae2208eea

# 128-coref-training-feature-cache Cache coref ranker training features between runs
Depends on: 127-coref-ranker-masked-gold

## User story
As an NLP developer, I want `train_coref_ranker` to reuse each document's tokenization, embedding, NER, and mention features from earlier runs, so that retraining with different epochs or seeds takes seconds instead of re-running the pipeline for about nine minutes.

## Acceptance criteria
- [ ] With `--cache-dir PATH` (default `config.root_dir / "cache" / "coref_features"`), each document's training example and its gold and dropped mention counts are stored, and a second run over the same inputs loads them without calling the pipeline; the log reports cache hits and misses.
- [ ] The cache key changes, so the document is rebuilt, when its id, source, text, or clusters change, or when the feature fingerprint changes: the source files of `lang3s.nlp.pipeline.coref`, the bundled and override gender data and noun lists, the spaCy model name and version, `config.ner_model`, and the file names, sizes, and modification times under `config.models_dir / "embedding"`.
- [ ] Entries are written atomically and loaded with `torch.load(weights_only=True)`; an unreadable, corrupt, or wrong-shaped entry is logged, discarded, and rebuilt, never crashing the run.
- [ ] `--no-cache` neither reads nor writes the cache, and a run that loads every document from the cache writes the same metrics and checkpoint tensors as an uncached run with the same seed and inputs.
- [ ] Offline unit tests with the fake pipeline cover a miss then a hit (the pipeline is not called on the hit), each key component causing a rebuild, a corrupt entry, `--no-cache`, and identical cached and uncached results.
- [ ] The training package README documents the cache location, what invalidates it, and `--no-cache`.

## Out of scope
- Caching for inference or other training commands.
- Cache size limits, eviction, or sharing a cache between machines.
- Changing features, the ranker, or the checkpoint schema.
