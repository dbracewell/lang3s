status: approved
approved_by: David Bracewell
approved_hash: 4b0cadf741395a2dae9230dd974028c08247c155e368fee0e2a7869ea1df806b

# 220-keyword-matching Match whole words, any of them, and ignore punctuation
Depends on: 204-sentence-search-api, 205-search-relevance-check

## User story
As an analyst, I want a search for several words to find the sentences that match most of them so that I can type a question or a few keywords and still get results.

## Context
Part of E12, to be done before 206. The measurement in 205 found three problems, which have to be solved together:
- `climate policy` finds only sentences with both words, so most longer queries find nothing by keyword.
- `taxes?` also searches for the "?", so it finds nothing unless the text has the mark too.
- The index splits words into letter pairs, so "art" finds "party". When any word may match, that noise lowers the ranking.

With `TokenBigram` and any word, nDCG@10 of hybrid search on short questions rose from .356 to .458 (en), .333 to .484 (es) and .221 to .279 (ja).

What changes for users: a space no longer means `AND`, and "minister" no longer finds "ministers". Hybrid search can still find "ministers" by meaning.

## Acceptance criteria
- [ ] `climate policy` finds sentences with either word. A sentence with both ranks above one with only one of them, if the sentences are otherwise alike.
- [ ] `climate AND policy` finds only sentences with both words, and `"climate policy"` only sentences with that phrase. `climate policy NOT tax` finds no sentence with "tax".
- [ ] `AND` joins only the terms right next to it: `climate policy AND tax` finds sentences with "climate", or with both "policy" and "tax". `(climate policy) AND tax` finds only sentences with "tax" and at least one of the other two.
- [ ] Punctuation at the start or end of an unquoted word is ignored: `¿taxes?` finds the same sentences as `taxes`. Symbols that are part of a name stay, as in `C++` and `C#`. Text in quotes is searched as typed. A query with only punctuation returns the same error as a query without words.
- [ ] A migration rebuilds the keyword index on sentences with `TokenBigram`, and its downgrade restores the current tokenizer. Afterwards "art" no longer finds "party", and Japanese words are still found inside a sentence.
- [ ] Running the measurement of 205 again with the API's own query syntax gives a hybrid nDCG@10 on short questions of at least .44 (en), .46 (es) and .26 (ja). The results are recorded in E12, with a new decision on the search head.

## Out of scope
- Matching other forms of a word (stemming).
- Splitting Japanese questions into words.
- The index on whole texts (`texts.content`).
- Training a search head.
