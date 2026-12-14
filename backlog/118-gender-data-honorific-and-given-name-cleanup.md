status: approved
approved_by: David Bracewell
approved_hash: 8b61e32a7c8360af3bed435fd320501bf5666b05254229ce98fd0e1b8c65bbbb

# 118-gender-data-honorific-and-given-name-cleanup Recognize noble honorifics and reject non-name given names in gender data
Depends on: 108-gender-data-training-builder

## User story
As an NLP developer, I want the gender data builder to treat noble titles as honorifics and record only proper-noun given names, so that `gender_data.json` built from Wikipedia biographies does not contain titles or capitalized sentence-initial words as given names.

## Acceptance criteria
- [ ] `Lady`, `Dame` (female), and `Lord` (male) are honorific prefixes, matched case-insensitively with the existing honorific rules, so `Lady Byron had her daughter watched` credits `byron` female once from the honorific and once from the possessive.
- [ ] A leading `Lady`, `Dame`, or `Lord` is stripped from phrase keys and given-name splitting, so `Lady Ada Lovelace` yields phrase `ada lovelace` and given name `ada`, and `Lady Byron` yields no given name.
- [ ] A multi-token `PERSON` span yields a given name only when its first token (after stripping an honorific) is tagged `PROPN`, so a capitalized sentence-initial verb such as `Acknowledging Aristotle` yields no given name while its phrase and head entries are still recorded.
- [ ] Offline unit tests in `backend/packages/training/tests/` cover each case above with hand-built spaCy `Doc`s, and the existing honorific and given-name tests still pass unchanged.

## Out of scope
- Changes to the possessive, reflexive, or subject-clause path patterns.
- Royal and religious titles (`King`, `Queen`, `Prince`, `Pope`).
- Rebuilding or committing `gender_data.json`.
