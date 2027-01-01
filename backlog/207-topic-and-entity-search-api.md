status: approved
approved_by: David Bracewell
approved_hash: 1ddbe5360c3d1f6deb4bf253bf532cbb4f3eff40888c3e69ef585454bd026463

# 207-topic-and-entity-search-api Find topics and KB entities by name, alias or meaning
Depends on: 204-sentence-search-api, 220-keyword-matching

## User story
As an analyst, I want to find topics and KB entities by typing words or a question so that I can open them or add them to my document search.

## Context
Part of E12. The search page (208) sends what the user typed to all searches, so these take the same `q` and `mode` as `GET /search/sentences`. The criteria builder (209) uses `mode=keyword` to suggest names while the user types, without loading the embedding model.

Today only `/kb` can search, by substring: "art" finds "Bart Smith", and "merkel angela" finds nothing. Topics have no search.

**Matching by name.** A KB entity has a canonical name and aliases, a topic has only a name. The words are those of `q` without operators, punctuation and anything excluded with `NOT`. Case is ignored. Results are ordered by the best of these:

| Order | A name or alias matches when | Example |
| --- | --- | --- |
| 1 | it has exactly these words | "angela merkel" finds Angela Merkel |
| 2 | each word typed is the start of one of its words, in any order | "merk ang" finds Angela Merkel |
| 3 | it occurs as a whole in `q` | "what is the capital of france" finds France |

Within one of these, the result in more documents comes first. Matches by meaning only come after all matches by name, closest first.

## Acceptance criteria
- [ ] `GET /search/kb-entities` (operation_id `searchKBEntities`) takes `q`, `mode`, `cursor` and `limit`. It returns the total and each matching entity once, with the fields of `GET /kb/entities` and the name or alias that matched, if any.
- [ ] `GET /search/topics` (operation_id `searchTopics`) takes the same parameters. It returns the total and each matching topic name once, even if several topics share it, with the number of different documents that have it. The `topic` criterion of 206 accepts that name.
- [ ] Names match and are ordered as in the table above. "art" does not find "Bart Smith" or "Party". In scripts without spaces, such as Japanese, a name that contains the typed text matches as order 2.
- [ ] `mode=keyword` matches only by name, returns every match and works while the embedding model is unavailable. `semantic` matches only by meaning, and `hybrid` (the default) does both.
- [ ] Matches by meaning are limited to the closest 20, above the configured minimum similarity. Topics and entities without a usable embedding are still found by name.
- [ ] Equal results are ordered by name and then by id, so that pages do not overlap.
- [ ] An empty or too long `q`, a syntax error or an unknown `mode` returns `422`. `%`, `_` and `\` in `q` have no special meaning. A request without a valid token returns `401`.
- [ ] The generated frontend client includes both operations.

## Out of scope
- Any page (208 and 209), and changing the search on `/kb`.
- Tolerating typing errors, and word forms such as plurals.
- Searching ontology types, or filtering entities by type.
