status: approved
approved_by: David Bracewell
approved_hash: 5a84b6d967c306cc8d17f73cb954bac92f02f0c9d12f087d80c3fd356aaefbd4

# 222-lemma-search-check Measure keyword search by lemmas
Depends on: 205-search-relevance-check, 220-keyword-matching, 221-common-words-in-sentence-search

## User story
As a maintainer, I want to measure keyword search by lemmas against today's search so that I decide from numbers whether to index the lemmas that we already store.

## Context
Part of E12. Keyword search compares words as they are written, so "minister" does not find "ministers". A Japanese question has no spaces and is searched as one phrase, so hybrid search on Japanese questions as written hardly gains from keywords (nDCG@10 .246, semantic alone .239).

The annotation pipeline already stores every token with its lemma, from spaCy models for English, Spanish and Japanese. A query could be split and lemmatized by the same models. Three things are unknown:
- **Index:** PGroonga ranks rare words higher, but matches by other rules outside its index. The ranking of Postgres' own `tsvector` ignores how rare a word is, but it matches the same way everywhere.
- **Short queries:** spaCy has little context, so a word can get another lemma in a query than in a sentence. Searching for the typed word as well could make up for that.
- **Language:** the API does not know the language of a query. Lemmas from all three models could be searched together.

## Acceptance criteria
- [ ] The score command of 205 also scores `keyword` and `hybrid` by lemmas, on the same sample and questions, with nDCG@10 and recall@100 per language, as written and short.
- [ ] It scores these settings: lemmas in PGroonga, lemmas in `tsvector`, and lemmas together with the words as written in PGroonga.
- [ ] It scores the best of these with the language of the question known, and with the lemmas of all three models.
- [ ] Sentences and questions are split and lemmatized by the same spaCy models as in the annotation pipeline.
- [ ] It prints the median and the slowest search time per setting, and the time to analyze a question.
- [ ] As in 205, it never writes to the database in `DATABASE_URL`, and a search that fails is reported and not counted as a result.
- [ ] The results and the decision are recorded in `backlog/epics/E12-hybrid-search.md`. Lemmas are worth a story of their own if, with the language unknown, hybrid nDCG@10 on short questions or questions as written rises by at least .02 in one language and falls by no more than .01 in any.

## Out of scope
- Changing the API, the index or the annotation pipeline. If the numbers call for it, that is a separate story.
- Languages without a spaCy model in the pipeline, and detecting the language of a query.
- Highlighting words that match by lemma.
- Larger spaCy models.
