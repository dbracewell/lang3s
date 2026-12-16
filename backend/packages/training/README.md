# Download English SpaCy and default GLiNER model

python -m lang3s.nlp download

# Download specific languages

python -m lang3s.nlp download -l en,es,ja

# Download only SpaCy models (no GLiNER)

python -m lang3s.nlp download --no-ner

# Train the coreference ranker

`lang3s.training.coref.train_coref_ranker` trains the in-document coreference ranker (`FastCorefRanker`). It runs every
document through the same `lang3s.nlp` steps as inference (spaCy tokenization, embedding, NER), aligns the gold
mentions to the ranker-eligible NER entities by head token, and builds features with the inference
`create_coref_mention`. Retrain it whenever mention features change.

## Sources and licenses

| Source | Format | License |
| --- | --- | --- |
| OntoGUM (OntoNotes-style coreference conversion of the GUM corpus, plus the GENTLE test set, from the Georgetown GUM project) | 3-column `.conll` | GUM annotations are CC BY 4.0. The texts keep the license of their source, per subcorpus: most are CC BY (for example Wikinews CC BY 2.5, Wikivoyage CC BY-SA), and wikiHow is CC BY-NC-SA 3.0. Reddit texts are not distributed, so those files contain only underscores; the reader skips these masked documents and logs the count. Check the GUM and GENTLE license files before redistributing anything. |
| WikiCoref (Ghaddar and Langlais, 2016) | CoNLL-2012 `.v4_gold_conll` | The text comes from English Wikipedia and is CC BY-SA. Follow the terms of the WikiCoref distribution for the annotations. |
| LLM-annotated JSONL (`coref_data.jsonl`) | One JSON object per line. Its `generated_text` marks each mention inline as `<m c="CLUSTER">...</m>` | Generated in-house with an LLM (the `model` field names it). Internal use only, and subject to the terms of the model provider. Records that still use the `c="COREF_ID"` placeholder are skipped and counted in the log. |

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
`InDocumentCoref.load_coref_model` reads (`embedding_dim`, `hidden_dim`, `max_distance_bins`, `model_state_dict`). Next
to it, it writes `coref.pt.metrics.json`, which records:
- the seed and the input files
- the dev antecedent accuracy, overall, per source, and per `gender_idx`

Two CPU runs with the same seed and data produce identical metrics. To use the new checkpoint, copy it to
`<root_dir>/models/coref.pt`.
