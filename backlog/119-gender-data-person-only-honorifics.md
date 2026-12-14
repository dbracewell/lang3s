status: approved
approved_by: David Bracewell
approved_hash: 42a9576e39309f2ff9de016ad022ced6652ef368b96bf36069d3105dad1ca7e3

# 119-gender-data-person-only-honorifics Credit honorific gender only to names inside PERSON entities
Depends on: 118-gender-data-honorific-and-given-name-cleanup

## User story
As an NLP developer, I want honorific prefixes to add gender counts only to names that named-entity recognition marks as people, so that titles inside office, place, and building names (`Lord Mayor`, `Lord Howe Island`, `Notre Dame Cathedral`, `Lady Chapel`) stop skewing common nouns in `gender_data.json`.

## Acceptance criteria
- [ ] An honorific credits a name only when the credited name token lies inside a `PERSON` entity span, whether the honorific itself is inside or outside that span, so `Mr. Patel`, `Mrs Smith`, and `Lady Byron` tagged as `PERSON` still receive honorific credit.
- [ ] `Lord Mayor`, `Lord Howe Island`, `Notre Dame Cathedral`, and `Lady Chapel` receive no honorific credit when the name tokens are outside any `PERSON` span or inside `ORG`, `FAC`, `GPE`, or `LOC` spans.
- [ ] Dependency-path credits are unchanged: `The Lord Mayor said he would resign` still credits `mayor` male once from the subject-clause path, and leading honorifics are still stripped from phrase keys.
- [ ] A name with no entity annotation at all receives no honorific credit, and the story 118 test expecting `Lord Byron lost his keys` without entities to credit `byron` twice is updated to expect one possessive credit.
- [ ] Offline unit tests in `backend/packages/training/tests/` cover each case above with hand-built spaCy `Doc`s, and all other existing honorific tests pass unchanged.

## Out of scope
- Changes to the honorific word list or the given-name rules.
- Training or tuning the spaCy NER model.
- Rebuilding or committing `gender_data.json`.
