status: approved
approved_by: David Bracewell
approved_hash: e9fb167fa0dc623abe0266ae9d8b67ac1279d8efb28e8d5788a6e65325a7e8a4

# 123-hobbs-gender-words-given-name-cleanup Remove given names from the Hobbs gendered word lists
Depends on: 122-gender-lexicon-coref-wiring

## User story
As an NLP developer, I want `MASCULINE_WORDS` and `FEMININE_WORDS` to hold only gendered common nouns and titles, so that given names take their gender from the `GenderLexicon` and a title such as `Mrs.` is not overridden by a hardcoded name.

## Acceptance criteria
- [ ] Every entry of `MASCULINE_WORDS` and `FEMININE_WORDS` in `_gender_words.py` that appears in the bundled `given_names` and is not in the bundled `person_nouns.txt` is removed (for example `jordan`, `mary`, `john`, `alex`, `jessie`, `marion`, `willie`); gendered nouns and titles such as `king`, `actress`, and `widow` stay.
- [ ] A unit test fails if either list contains an entry that is in the bundled `given_names` and not in `person_nouns.txt`.
- [ ] Hobbs gives `Mrs. Jordan` `{"Fem"}` (the title now applies), a bare `Jordan` the ambiguous `{"Masc", "Fem"}` from the lexicon, and `Mary` and `John` the same genders as before, now from the lexicon.
- [ ] `test_hobbs_coref.py`, `test_coref_gender_lexicon_wiring.py`, and `test_gender_lexicon.py` pass without weakening any existing assertion; a test that relied on a removed name is changed only to supply that name through the lexicon.

## Out of scope
- Changing the lexicon thresholds or the bundled `gender_data.json.gz`.
- Group nouns and plural animacy (story 124).
- Retraining the coref ranker.
