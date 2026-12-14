status: approved
approved_by: David Bracewell
approved_hash: b19ffbea772d51e105cb6696b14ad67d576933c126b64f52cf5450fb051581cd

# 117-wikipedia-biography-corpus Generate a reproducible Wikipedia biography corpus for gender data
Depends on: 108-gender-data-training-builder

## User story
As an NLP developer, I want a command that regenerates the English Wikipedia biography corpus used to build `gender_data.json`, so that the gender counts can be rebuilt from the same source whenever the builder changes.

## Acceptance criteria
- [ ] Running `python -m lang3s.training.coref.build_wiki_bio_corpus --output PATH --max-words N [--config 20231101.en]` streams the `wikimedia/wikipedia` dataset and writes biography paragraphs of at least 20 words to `PATH`, one whitespace-normalized paragraph per line, stopping once `N` words are written.
- [ ] Biography detection accepts leads such as `Albert Einstein (14 March 1879 – 18 April 1955) was …` and `Aga Khan I (1804–1881) was …`, and rejects disambiguation pages (`may refer to`, `(disambiguation)` titles), event leads such as `American Civil War (1861–1865) was …`, and leads whose subject comes after `is`/`was`.
- [ ] Alongside `PATH`, the command writes `PATH.meta.json` with the dataset name, config, `max_words`, article, biography, and word counts, and the CC BY-SA 4.0 attribution for Wikipedia text.
- [ ] Output is written to a temporary file and renamed only on success, so an interrupted or failed run never leaves a partial corpus at `PATH`; `--max-words` below 1 exits with an argparse error before any download.
- [ ] `datasets` is declared in `lang3s-training` and imported lazily, so importing the module needs no network or dataset cache, and the process exits cleanly after streaming.
- [ ] Offline unit tests in `backend/packages/training/tests/` verify biography detection, paragraph filtering, the word limit, metadata, and atomic writes using a fake dataset loader without network downloads.

## Out of scope
- Changes to `build_gender_data` extraction patterns or its CLI.
- Exact Wikidata-based biography filtering.
- Committing generated corpora or `gender_data.json` to the repository.
