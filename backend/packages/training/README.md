# Download English SpaCy and default GLiNER model

python -m lang3s.nlp download

# Download specific languages

python -m lang3s.nlp download -l en,es,ja

# Download only SpaCy models (no GLiNER)

python -m lang3s.nlp download --no-ner

# Build the Wikinews coreference corpus

`lang3s.training.coref.build_wikinews_coref` has an LLM (through `lang3s.ml.agent.get_agent`, using the configured
`AGENT_MODEL`) mark the coreference chains of English Wikinews articles. The output is JSONL in the inline
`<m c="CLUSTER">...</m>` format.

- Source: the Hugging Face dataset `izumi-lab/wikinews-en-20230728`, pinned to revision
  `682cb1079b7b726cdb337275b2343043d10f9fd6` (Wikinews dump of 2023-07-28).
- License: Wikinews text is CC BY 2.5. Attribute it to the Wikinews contributors (https://en.wikinews.org/).
- Articles are selected with the same seeded title hash as `build_wiki_bio_corpus`, and repeated titles are dropped.
- Article text is normalized with `lang3s.core.normalizers.normalize_text` (the same normalization the NLP pipeline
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

# Build the embedding training data

`embedding-build-data` collects unique English, Spanish and Japanese texts and stores the teacher model's vector for each
(`sentence-transformers/paraphrase-multilingual-mpnet-base-v2`, Apache 2.0). Run it from the repo root:

```
pnpm uv run python -m lang3s.training embedding-build-data --output-dir <data_dir>/embedding
```

| Source | Languages | License |
| --- | --- | --- |
| Wikipedia (`wikimedia/wikipedia`, dump of 2023-11-01) | en, es, ja | CC BY-SA 3.0 and GFDL |
| Wikinews (`izumi-lab/wikinews-en-20230728`, `izumi-lab/wikinews-ja-20230728`, `Fumika/Wikinews-multilingual`) | en, es, ja | CC BY 2.5 |
| Tatoeba (`sentence-transformers/parallel-sentences-tatoeba`) | es, ja | CC BY 2.0 |
| all-nli (`sentence-transformers/all-nli`) | en | SNLI: CC BY-SA 4.0; MultiNLI: CC BY 3.0, CC BY-SA 3.0, MIT and other |

Every dataset and the teacher are pinned to a revision. Wikinews, Tatoeba and all-nli each give at most 30% of a
language's texts, and Wikipedia fills the rest. `--help` lists the options for size, text length, held-out part and seed.

The output directory must not exist yet, and it appears only when the build is complete:
- `train.jsonl` and `heldout.jsonl`: one `text`, `language` and `source` per line. The two files share no text.
- `train.npy` and `heldout.npy`: float16 vectors, one row per line of the JSONL file, not normalized to unit length
- `manifest.json`: the settings, and the name, revision, license and text count of each source and the teacher

The data is not committed to the repository. Anyone who shares it must attribute the Wikipedia, Wikinews and Tatoeba
contributors under the licenses above.

# Train and compare the embedding model

`embedding-train` trains the model on that data. It starts from XLM-RoBERTa base (MIT, pinned revision) and trains the
last two layers and a compression to 384 values. Everything below stays as it is in the base model, because the event
and phrase adapters read those layers. Run it from the repo root:

```
pnpm uv run python -m lang3s.training embedding-train --data-dir <data_dir>/embedding --output-dir <data_dir>/embedding-model
```

`--help` lists the options for epochs, batch size, learning rate and seed. Neither output may exist yet, and both appear
only when the training is complete:
- `<output-dir>`: the encoder, its tokenizer, `nli_compressed.pt` (the compression), and a `README.md` that lists the
  base model, the teacher and the training sources with their licenses
- `<output-dir>-expansion.pt`: the layer that rebuilds the teacher's 768 values. Only training uses it.

`embedding-compare` scores two model directories and the teacher on human-rated sentence pairs in English, Spanish,
Japanese and English-Spanish. It also prints the share of pairs above each configured topic threshold:

```
pnpm uv run python -m lang3s.training embedding-compare <ROOT_DIR>/models/embedding <data_dir>/embedding-model
```

To use the new model, replace `<ROOT_DIR>/models/embedding` with a copy of the output directory. Vectors of different
models cannot be compared, so all stored embeddings must then be computed again. Check the `TOPIC_MODEL_*_THRESHOLD`
settings too: if the shares differ between the two models, the thresholds need to change.

# Build the phrase chunker's training data

`phrase-chunk-build-data` turns the openly licensed texts of [GUM](https://gucorpling.org/gum/), an English corpus, into
training data for the `phrase_chunk` adapter. It derives the phrase labels from GUM's phrase structure trees with the
conventions of CoNLL-2000. It downloads nothing and accepts only release V11.1.0, so get that release first:

```
git clone --branch V11.1.0 --depth 1 https://github.com/amir-zeldes/gum <gum_dir>
```

Then run it from the repo root. Relative paths start at `backend/`, so give full paths:

```
pnpm uv run python -m lang3s.training phrase-chunk-build-data --gum-dir <gum_dir> --output-dir <data_dir>/phrase_chunk
```

GUM's annotations are CC BY 4.0, but each text keeps its own license. Only these text types are used:

| Text type | Source | License |
| --- | --- | --- |
| academic | Conference papers and journal articles | CC BY 4.0 (`GUM_academic_lighting`: CC BY 3.0) |
| bio | Wikipedia | CC BY-SA 3.0 |
| interview, news | Wikinews | CC BY 2.5 |
| voyage | Wikivoyage | CC BY-SA 3.0 |

GUM's `LICENSE.txt` forbids commercial use of most other text types, or gives no license for them. Court texts are left
out because at least one comes from a corpus under a no-derivatives license, and `GUM_academic_eegimaa` because its
license could not be confirmed.

The output directory must not exist yet, and it appears only when the build is complete:
- `train.conll`, `validation.conll` and `test.conll`: one word and its label per line, with GUM's own split by document
- `manifest.json`: the release, the license of the annotations, and the source address and license of each document

The build stops if validation or test has a label that training lacks, because the trainer refuses such data.

The word types in GUM are checked by hand, but its trees are the output of a parser that was guided by those word types.
Some trees are wrong, and so are the labels derived from them.

The data is not committed to the repository. Anyone who shares it must name GUM and its annotators, cite the paper in
`manifest.json`, attribute the texts to their sources, and follow the share-alike terms of the CC BY-SA texts.

# Label more training data for the phrase chunker

`phrase-chunk-label-data` lets an LLM label English Wikinews sentences, as an addition to the GUM data. It works with any
server that has an OpenAI-compatible API. Set `AGENT_BASE_URL` and `AGENT_MODEL`, and `AGENT_API_KEY` if the server needs
a key. Then run it from the repo root:

```
pnpm uv run python -m lang3s.training phrase-chunk-label-data --gum-data-dir <data_dir>/phrase_chunk \
    --output-dir <data_dir>/phrase_chunk_wikinews --llm-license "Apache 2.0"
```

- `--gum-data-dir` is a directory written by `phrase-chunk-build-data`. The examples in the prompt come from its
  training data.
- `--llm-license` is the license of the LLM, for the manifest. Check that it allows training other models.
- `--min-f1` (80) is the lowest acceptable F1 of the LLM. The LLM first labels the GUM validation sentences, and the
  command prints its scores for each label. It stops there if the overall F1 is lower.
- `--sentences` (10000) is the number of Wikinews sentences to label. Fewer are kept.
- `--seed` (0) decides which sentences are labeled and which examples the prompt has.
- `--concurrency` (4) is the number of requests at a time.

Only whole sentences of 5 to 60 words are labeled, and each only once. Articles that are also in GUM are left out, and so
are sentences with the same words as one in the GUM validation or test data.

A sentence is kept only if the LLM left its words unchanged, used only labels of the GUM training data, and gave the same
labels as rules on the spaCy parse. The command prints how many sentences were kept, and how many were rejected for each
reason. The comparison removes many errors, but it favors sentences with frequent labels: the rules
are less reliable for rare ones such as `ADJP` and `CONJP`, so these are rarer in the data than in normal text.
With `Qwen3.8-27B`, expect about a third of the sentences to be kept (63 of 200 in a real run).

A run takes hours. Every answer is saved in `.<name>.partial` beside the output directory, so the same command continues
an interrupted run. `--sentences`, `--min-f1` and `--concurrency` may change in between. With another model, LLM license,
seed or GUM data, the command refuses to continue: repeat the first command, or delete that directory to start again.

The output directory must not exist yet, and it appears only when all sentences are labeled:
- `train.conll`: one word and its label per line, like the GUM data
- `manifest.json`: the source with its revision and license, the name and license of the LLM, its F1, and the counts

Pass the data to `phrase-chunk-train` together with the GUM data:

```
--extra-train <data_dir>/phrase_chunk_wikinews/train.conll "English Wikinews, labeled by <model>" "CC BY 2.5"
```

The text of Wikinews is [CC BY 2.5](https://creativecommons.org/licenses/by/2.5/). Anyone who shares the data must
attribute it to the contributors of [English Wikinews](https://en.wikinews.org/). It comes from the
`izumi-lab/wikinews-en-20230728` dataset on the Hugging Face Hub. The data is not committed to the repository.

# Train and compare the phrase chunker

`phrase-chunk-train` trains the `phrase_chunk` adapter on that data, with the settings of the adapter in use. The
embedding model must be installed in `<ROOT_DIR>/models/embedding`. The adapter reads only the layers that are unchanged
from XLM-RoBERTa base (MIT). Run it from the repo root:

```
pnpm uv run python -m lang3s.training phrase-chunk-train --data-dir <data_dir>/phrase_chunk \
    --output-dir <data_dir>/phrase-chunk-adapter
```

- `--extra-train FILE SOURCE LICENSE` adds a CoNLL file to the training data. Repeat it for more files. Sentences that
  are also in the validation or test data are dropped, and labels that the GUM training data lacks stop the training.
- `--help` lists the options for epochs, batch size, learning rate and seed. Training stops early when the validation
  score no longer improves, and the best epoch is kept.

The output directory must not exist yet, and it appears only when the training is complete. It holds the files of an
adapter and a `README.md` that lists the base model and all sources with their licenses.

`phrase-chunk-compare` shows what changes when adapter B replaces adapter A. It writes nothing:

```
pnpm uv run python -m lang3s.training phrase-chunk-compare <ROOT_DIR>/models/adapters/phrase_chunk \
    <data_dir>/phrase-chunk-adapter --data-dir <data_dir>/phrase_chunk \
    --coref-dataset packages/training/tests/fixtures/coref_benchmark.json --text <text_file>
```

It prints:
- precision, recall and F1 of each label on `test.conll`. GUM's labels do not follow CoNLL-2000 exactly, so an adapter
  that was trained on other data scores lower here than it deserves.
- the coreference score with each adapter and without one, for a dataset that `coref-eval` can read. OntoGUM has the same
  texts as GUM, so it is not a fair dataset for an adapter that was trained on GUM.
- how many events in the text file differ, with up to 10 examples

To use the new adapter, replace `<ROOT_DIR>/models/adapters/phrase_chunk` with a copy of the output directory.

# Evaluate coreference

The benchmark, CoNLL metrics, and corpus evaluation code live in `lang3s.training.coref.eval`:

```
pnpm uv run python -m lang3s.training coref-eval --dataset packages/training/tests/fixtures/coref_benchmark.json \
    --profile sieve+hobbs --neural f-coref
```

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
