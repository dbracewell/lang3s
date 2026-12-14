status: approved
approved_by: David Bracewell
approved_hash: cc340d34004dccb0314efce5e251cf0cedf1b2a42c54f3ad6bb21bffc83b410f

# 108-gender-data-training-builder Build statistical gender, number, and animacy data for coreference
Depends on: none

## User story
As an NLP developer, I want a training builder that extracts and merges statistical gender, number, and animacy counts from corpora and lexical seeds, so that coreference resolution covers given names and common nouns beyond hardcoded word lists.

## Acceptance criteria
- [ ] A builder module under `backend/packages/training/src/lang3s/training/coref/` implements Bergsma and Lin dependency-path bootstrapping over parsed text, recording `[male, female, neutral, plural]` counts from possessive co-arguments (`he lost his X`), reflexives (`Mary saw herself`), subject-clause pronouns (`the doctor said she`), and honorific prefixes (`Mr. Patel`).
- [ ] The builder aggregates counts under normalized full phrases, lemmatized head nouns, and given names (first token of multi-token `PERSON` spans) and merges counts deterministically across multiple sources.
- [ ] Seed extractors support built-in English gendered nouns and titles, optional NLTK `names` and WordNet hypernyms, and optional CSV name-frequency files with `name,sex,count` columns (such as SSA baby names).
- [ ] Missing input files or malformed CSV schemas raise clear `FileNotFoundError` or `ValueError` exceptions instead of silently skipping data.
- [ ] Running `python -m lang3s.training.coref.build_gender_data` with `--output PATH` and `--min-count N` writes deterministically sorted JSON with schema version metadata, filtering entries below `N`.
- [ ] Offline unit tests in `backend/packages/training/tests/` verify dependency-path extraction, given-name splitting, CSV seeding, min-count filtering, and JSON output using synthetic sentences and temporary files without network downloads.

## Out of scope
- Runtime loading of `gender_data.json` in `lang3s.nlp` (story 109).
- Non-English morphological gender extraction.
- Retraining `FastCorefRanker` weights (`coref.pt`).
