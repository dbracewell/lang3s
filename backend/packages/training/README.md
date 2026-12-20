# Download English SpaCy and default GLiNER model

python -m lang3s.nlp download

# Download specific languages

python -m lang3s.nlp download -l en,es,ja

# Download only SpaCy models (no GLiNER)

python -m lang3s.nlp download --no-ner

# Build the Wikinews coreference corpus

`lang3s.training.coref.build_wikinews_coref` has an LLM (through `lang3s.ml.agent.get_agent`, using the configured
`AGENT_MODEL`) mark the coreference chains of English Wikinews articles. The output is JSONL in the inline
`<m c="CLUSTER">...</m>` format, so it can be passed to `train_coref_ranker --input`.

- Source: the Hugging Face dataset `izumi-lab/wikinews-en-20230728`, pinned to revision
  `682cb1079b7b726cdb337275b2343043d10f9fd6` (Wikinews dump of 2023-07-28).
- License: Wikinews text is CC BY 2.5. Attribute it to the Wikinews contributors (https://en.wikinews.org/).
- Articles are selected with the same seeded title hash as `build_wiki_bio_corpus`, and repeated titles are dropped.
- Article text is normalized with `lang3s.core.normalizers.normalize_text` (the same normalization the ranker pipeline
  applies) before anything else. The normalized text is what `--max-chars` measures, what the LLM sees, and what the
  annotation must reproduce, so stored records have no paragraph breaks.

Run this from the repo root:

```
pnpm uv run --package lang3s-training python -m lang3s.training.coref.build_wikinews_coref \
    --output <data_dir>/wikinews_coref.jsonl --sample-rate 0.05 --seed 0 --limit 500
```

Options:
- `--sample-rate` (default 1.0, in (0, 1]) and `--seed` (default 0) choose the articles
- `--limit` caps the number of LLM calls in one run
- `--max-chars` (default 12000) skips longer articles without calling the LLM

An annotation is rejected when removing the tags does not reproduce the normalized article exactly, tags are malformed or
unbalanced, two tags cover the same span or a tag is empty, or a cluster joins a `PERSON` with an `ORG` or `GPE`.
Rejections are logged and appended to `wikinews_coref.jsonl.rejected.jsonl` with the reason. Each article is appended
and fsynced as one line, so rerunning the same command resumes: articles already in the output or the rejected file are
skipped, and an interrupted run loses at most one article. `wikinews_coref.jsonl.meta.json` records the dataset,
revision, dump date, license, seed, sample rate, model, and counts (articles, sampled, duplicates, already done, too
long, written, rejected per reason, and total records).

# Train the coreference ranker

`lang3s.training.coref.train_coref_ranker` trains the coreference ranker (`FastCorefRanker`) on the examples the
hybrid pipeline's neural semantic pass scores. It runs every document through the `lang3s.nlp` steps that run before
coref at inference (spaCy tokenization, embedding, heavy tagger, NER), extracts mentions with `extract_sieve_mentions`,
and runs the `sieve` stage (the speaker pass and the deterministic sieves) on a `CorefState`. The shared builder
`iter_anaphor_examples` then gives every anaphor (a non-pronoun mention whose cluster is still a singleton), its
candidate clusters, their cluster-enriched features and distance buckets, exactly as the neural pass sees them.

Gold mentions align to the sieve mentions by head token (the exact span is preferred, and each mention is used once),
so non-entity noun phrases such as `the tech giant` align too. A candidate cluster is a gold antecedent when it holds a
mention aligned to the anaphor's gold cluster. An anaphor with no gold antecedent among its candidates, including one
that is no gold mention at all, is trained toward the no-antecedent score. Retrain it whenever mention
features change.

The command trains the version-2 ranker. Besides the span embedding, POS, NER class, gender and distance, every
mention carries its determiner class (proper, definite, demonstrative, possessive, indefinite, bare, or unknown), its
grammatical number, and its head token's embedding, and a non-entity common-noun head listed in the bundled
`nominal_classes.txt` (WordNet 3.0 first-sense classes) takes that class as its NER class. The scorer also sees the
head-to-head embedding similarity. The no-antecedent score is computed per anaphor by a small scorer over the
anaphor's own features instead of one global `dummy_score`, so `"the company"` and `"a company"` can differ.

## Sources and licenses

| Source | Format | License |
| --- | --- | --- |
| OntoGUM (OntoNotes-style coreference conversion of the GUM corpus, plus the GENTLE test set, from the Georgetown GUM project) | 3-column `.conll` | GUM annotations are CC BY 4.0. The texts keep the license of their source, per subcorpus: most are CC BY (for example Wikinews CC BY 2.5, Wikivoyage CC BY-SA), and wikiHow is CC BY-NC-SA 3.0. Reddit texts are not distributed, so those files contain only underscores; the reader skips these masked documents and logs the count. Check the GUM and GENTLE license files before redistributing anything. |
| WikiCoref (Ghaddar and Langlais, 2016) | CoNLL-2012 `.v4_gold_conll` | The text comes from English Wikipedia and is CC BY-SA. Follow the terms of the WikiCoref distribution for the annotations. |
| LLM-annotated JSONL (`coref_data.jsonl`) | One JSON object per line. Its `generated_text` marks each mention inline as `<m c="CLUSTER">...</m>` | Generated in-house with an LLM (the `model` field names it). Internal use only, and subject to the terms of the model provider. Records that still use the `c="COREF_ID"` placeholder are skipped and counted in the log. |
| LLM-annotated Wikinews JSONL (`wikinews_coref.jsonl`, built by `build_wikinews_coref`, below) | Same JSONL format, plus `article_id`, `title`, `url`, `model`, `source` (`wikinews`) and `genre` (`news`) | The article text is from English Wikinews, CC BY 2.5: attribute Wikinews contributors. The annotations are generated with an LLM (the `model` field names it) and are subject to the terms of the model provider. |

No corpus, checkpoint, or metrics file is committed. `.gitignore` excludes `*.conll`, `*.v4_gold_conll`,
`coref_data.jsonl`, `*.pt`, and `*.pt.metrics.json`.

## Command

Run this from the repo root. Each `--input` is a corpus file or a directory of corpus files, and the flag can be repeated:

```
pnpm uv run --package lang3s-training python -m lang3s.training.coref.train_coref_ranker \
    --input <data_dir>/ontogum/conll \
    --input <data_dir>/wikicoref \
    --input <data_dir>/coref_data.jsonl \
    --output <models_dir>/coref.pt
```

Options:
- `--epochs` (default 10)
- `--seed` (default 13), which seeds the document split, the shuffling, and torch
- `--dev-fraction` (default 0.1), the fraction of whole documents held out for dev

The command checks every input path before it loads any model. It writes `coref.pt` atomically with the keys that
`HybridCorefPipeline.load` reads (`embedding_dim`, `hidden_dim`, `max_distance_bins`, `model_state_dict`),
`"example_format": "hybrid-v1"`, `"feature_version": 2` and `"meta_dim": 16`. `HybridCorefPipeline.load` builds the
ranker version the checkpoint records: a checkpoint without `feature_version` (story 129 and earlier) loads as the
legacy version-1 ranker with its constant `dummy_score`, unchanged. `HybridCorefPipeline.load` still loads a checkpoint
without `example_format` but logs a warning that it was trained on legacy entity-only examples. Next to it, the command writes `coref.pt.metrics.json`,
which records:
- the seed and the input files
- the dev antecedent accuracy, overall, per source, per `gender_idx`, and per anaphor kind (`dev_accuracy_by_kind`:
  `entity` or `nominal`, a non-entity noun phrase)
- `gold_mentions`, the number of aligned and dropped gold mentions per kind (`entity`, `nominal`, `pronoun`) over the
  train and dev documents. An aligned mention takes its kind from the sieve mention; a dropped one is `entity` when its
  head token lies inside an entity, else `pronoun` when its head token is a pronoun, else `nominal`
- `masked_train_mentions` and `masked_dev_mentions`, the number of mentions whose gold antecedents are all hard-masked
  by `FastCorefRanker` (for example a `Masc` anaphor whose only gold antecedent is `Neut`)

No model can get a masked mention right, so masked training mentions add nothing to the loss or its gradient, and the
per-epoch mean train loss is averaged over unmasked mentions only. A mention whose gold is the dummy (no antecedent) is
never masked. Masked dev mentions still count as wrong in every dev accuracy figure. Both counts are also logged.

The per-source accuracy names OntoGUM documents `ontogum` and WikiCoref documents `wikicoref`. A JSONL document takes
its name from the record's `source` field (for example `wikinews`), and falls back to `jsonl` when the field is missing
or is not a non-empty string.

Two CPU runs with the same seed and data produce identical metrics. To use the new checkpoint, copy it to
`<root_dir>/models/coref.pt`.

To compare checkpoints, for example the story 129 and story 130 rankers, on the story 116 benchmark, pass each one to
`coref-eval` as `--checkpoint NAME=PATH`. Each becomes the profile `hybrid:NAME`, reported in the CoNLL F1 table and
per phenomenon (including `nominal_alias` and `precision_trap`). The benchmark, CoNLL metrics, and corpus evaluation
code live in `lang3s.training.coref.eval`:

```
pnpm uv run python -m lang3s.training coref-eval --dataset packages/training/tests/fixtures/coref_benchmark.json \
    --profile sieve+hobbs --checkpoint 129=<models_dir>/coref-129.pt --checkpoint 130=<models_dir>/coref.pt
```

## Feature cache

Running every document through tokenization, embedding, the heavy tagger, and NER is the slow part of training, so the
command caches each document's training example and its gold mention counts per kind. A later run with different `--epochs` or
`--seed` loads them instead of calling the pipeline, and the log reports the cache hits and misses.

- `--cache-dir PATH` sets the cache directory. The default is `<root_dir>/cache/coref_features` (`config.root_dir`).
- `--no-cache` neither reads nor writes the cache, and runs every document through the pipeline.

A document is rebuilt when its entry key changes. The key covers the document id, source, text, and gold clusters,
plus a feature fingerprint of:
- the source and data files directly in the `lang3s.nlp.pipeline.coref` folder (not the `eval/` subpackage), including
  the person and group noun lists,
  `nominal_classes.txt`, and the bundled `gender_data.json.gz`, which is the only gender data the lexicon reads
- `lang3s.nlp.pipeline.core`, which back-fills the span embeddings
- the source files of `lang3s.nlp.pipeline.heavy_tagger`
- the spaCy model name and installed version
- `config.ner_model` (`NER_MODEL`)
- the names, sizes, and modification times of the files under `<models_dir>/embedding` and `config.adapters_dir`
  (the heavy tagger weights)

Each entry also records its format version (3 since the determiner, number and head-embedding features), so entries in
an older format are discarded and rebuilt.

Anything else that changes features, such as a different `lang3s.nlp` embedding or NER code path, is not detected:
delete the cache directory or pass `--no-cache`. Entries are written atomically and read with
`torch.load(weights_only=True)`. An unreadable or malformed entry is logged, deleted, and rebuilt. A run that loads every
document from the cache writes the same metrics and checkpoint as an uncached run with the same seed and inputs.
