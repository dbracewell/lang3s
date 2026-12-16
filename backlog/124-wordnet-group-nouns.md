status: approved
approved_by: David Bracewell
approved_hash: 8087a34c11e2ae1dff75fe6f8e44b55508ce9af9d365ca657070886bec871f79

# 124-wordnet-group-nouns Mark group-of-people nouns as collective animate for coreference
Depends on: 122-gender-lexicon-coref-wiring

## User story
As an NLP developer, I want nouns that name groups of people, such as `band`, `team`, and `crew`, to be known as collective and animate, so that Hobbs can link them to `they` instead of treating them only as inanimate `it`.

## Acceptance criteria
- [ ] A bundled `group_nouns.txt` next to `_gender_lexicon.py` lists the single-word WordNet 3.0 nouns whose first noun sense is `social_group.n.01`, `people.n.01`, or one of their hyponyms (about 870 words, including `band`, `team`, `crew`, `family`, `audience`, and `public`; `group.n.01` is too broad because it also covers taxa and abstract collections), with a header recording the source, license, selection rule, and the exact regeneration command; no WordNet at runtime.
- [ ] `GenderInfo` gains `collective: bool` (default `False`), and `GenderLexicon.lookup_noun` returns `collective=True`, gender `{"Neut"}`, and animate `True` for group nouns, whatever their `heads` counts; person-noun and other non-person results are unchanged.
- [ ] Hobbs `extract_mention_features` gives a group-noun mention animacy `"collective"` and number `"any"`, so both `it` and `they` agree with `the band`, while `the injury` stays inanimate and singular.
- [ ] `NOTICE` mentions `group_nouns.txt`, and unit tests use hand-built documents and in-memory lexicons with no model downloads.

## Out of scope
- Ranker `gender_idx` changes for group nouns and retraining `FastCorefRanker` (story 125).
- Organization entities, which already get `collective` animacy.
