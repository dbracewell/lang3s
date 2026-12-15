status: approved
approved_by: David Bracewell
approved_hash: f532ac4415c653f3c865f04d0d88b3582bcb41566708eb1c13f675c9bdefce13

# 122-gender-lexicon-coref-wiring Use GenderLexicon in Hobbs and the neural coref ranker
Depends on: 109-gender-lexicon-runtime-integration

## User story
As an NLP developer, I want Hobbs and the neural ranker to consult the `GenderLexicon` when building mention features, so that both resolvers know the gender, number, and animacy of names and nouns missing from hardcoded sets.

## Acceptance criteria
- [ ] Hobbs `extract_mention_features` consults `GenderLexicon` after explicit morphological tags and honorific titles, so a mention with a morphological gender tag or a title such as `Mrs.` keeps that gender regardless of the lexicon.
- [ ] Hobbs falls back to its current behavior for tokens the lexicon does not know, and existing Hobbs tests pass unchanged.
- [ ] `create_coref_mention` in `_coref_ranker.py` populates `gender_idx` (`Masc`, `Fem`, `Neut`, `Plur`) from `GenderLexicon` for non-pronoun mentions instead of leaving `Person` mentions at `0`; an ambiguous `{"Masc", "Fem"}` result leaves `gender_idx` at `0`.
- [ ] Proper-name mentions are looked up with `lookup_name` and common-noun mentions with `lookup_noun`, so `Mr. Smith` gets `Masc` from the title and `the injury` never gets `Masc` or `Fem`. Because `given_names` also lists common surnames (for example `smith` is about 29:1 male in the SSA data), a single-token proper-name mention is not looked up when the same token is the last token of a multi-token `PERSON` mention in the document: after `John Smith`, a bare `Smith` takes no lexicon gender, while a bare `Mary` gets `Fem`.
- [ ] Unit tests use hand-built spaCy Docs and a small in-memory `GenderLexicon`, with no model downloads; `test_pipeline_light_imports.py` continues to pass.

## Out of scope
- Modifying `FastCorefRanker` architecture or checkpoint schema.
- Retraining the ranker on the new `gender_idx` values.
- Replacing existing `MASCULINE_WORDS` and `FEMININE_WORDS` fallbacks.
