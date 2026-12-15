status: approved
approved_by: David Bracewell
approved_hash: 8c242d2594cb8dc4074a6f5ded9bd879e7c4b7ac5384bc26d556943ba09f9d63

# 109-gender-lexicon-runtime-integration Load trained gender data into a runtime GenderLexicon
Depends on: 108-gender-data-training-builder, 121-gender-data-gzip-output

## User story
As an NLP developer, I want a `GenderLexicon` that loads trained gender data and answers gender, number, and animacy lookups, so that coreference components can know about names and nouns missing from hardcoded sets.

## Acceptance criteria
- [ ] A `GenderLexicon` in `lang3s.nlp.pipeline.coref` loads a bundled default `gender_data.json.gz` packaged in `lang3s.nlp` (read with the standard-library `gzip` module) and overlays `config.models_dir / "gender_data.json.gz"`, or `config.models_dir / "gender_data.json"` when no `.gz` override exists. Both are loaded lazily on first lookup, not at import.
- [ ] Given `[male, female, neutral, plural]` counts and configurable minimum-count and probability-ratio thresholds, the lexicon infers gender (`{"Masc"}`, `{"Fem"}`, `{"Neut"}`, or ambiguous `{"Masc", "Fem"}`), number (`"Sing"` or `"Plur"`), and animacy.
- [ ] Strongly skewed names such as `Priya`, `Mateo`, `Boris`, and `Kamala` resolve to their dominant gender, while balanced unisex names such as `Jordan` (about 3:1 male) and `Taylor` (about 3:1 female) remain ambiguous `{"Masc", "Fem"}` animate under the default thresholds.
- [ ] Proper-name lookups take gender only from the `given_names` section, keyed on the first name with any honorific removed. They never use the `heads` or `phrases` sections, so surname heads such as `smith` (counts skewed by a male-heavy corpus) do not assign a gender.
- [ ] Common-noun lookups use `heads` and `phrases` gender only when the head is a person noun from a bundled person-noun list (for example, derived from WordNet `person.n.01` hyponyms; no WordNet at runtime). Inanimate heads skewed toward male by the possessive pattern, such as `injury`, `source`, and `career`, stay `{"Neut"}` or unknown and never resolve to `{"Masc"}` or `{"Fem"}`.
- [ ] A missing, unreadable, or corrupt (bad gzip or bad JSON) override file logs a warning and falls back to bundled defaults; `test_pipeline_light_imports.py` continues to pass without importing heavy dependencies.

## Out of scope
- Using the lexicon in Hobbs or the neural ranker (story 122).
- Training or regenerating the gender data from raw corpora (stories 108 and 121).
- Cleaning the inanimate-head and surname noise out of the data at build time (this story handles it at lookup time).
