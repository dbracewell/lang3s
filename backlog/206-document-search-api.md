status: approved
approved_by: David Bracewell
approved_hash: 6ac490964d3e5d6e5f44aae6d39156cdc578d60c3f3abcd7626b71812be9d8e0

# 206-document-search-api Search documents by a list of criteria
Depends on: 204-sentence-search-api, 205-search-relevance-check, 220-keyword-matching

## User story
As an analyst, I want to search documents by any mix of text, topics, KB entities and examples so that I can collect everything relevant to a question in one search.

## Context
Part of E12. Projects (E13) save the same list of criteria. Each criterion gives a ranked list of documents, and the lists are merged with RRF as in 204.

| Criterion | Matches a document when | Ranked by |
| --- | --- | --- |
| `text` | a sentence matches, with the query syntax of 220 and the `mode` of 204 (`hybrid` by default) | its best sentence |
| `topic` | a sentence is assigned to a topic with that name | number of such sentences |
| `kb_entity` | a mention is linked to the entity | number of mentions |
| `similar_document` | its embedding is close to that document's | similarity |
| `similar_sentence` | one of its sentences is close to that sentence | similarity |

**Common words.** Any word of a text criterion may match (220), so "what is the capital of france" would match most of the corpus, and "select all results" in a project (E13) would be useless. A word is therefore *common* if it occurs in more than 10% of the sentences of any one language in the corpus. Counting per language matters because a few Spanish documents among many English ones would otherwise have no common words. Languages with fewer than 1,000 sentences are left out, because their counts say little. This needs no word lists. On the English sample of 205, it ignores 16 words such as "the", "of" and "from", and a typical question then matches 4.5% of the sentences instead of 67%. In Spanish it is 1.7% instead of 78%.

## Acceptance criteria
- [ ] `POST /search/documents` (operation_id `searchDocuments`) takes 1 to 20 criteria of the types above, each with an optional `required` flag, plus `cursor` and `limit`. It returns each matching document once, with id, title and score, and the total.
- [ ] Without required criteria, a document that matches any criterion is returned. With required criteria, a document must match all of them, and the other criteria only affect the order.
- [ ] In a text criterion, a document does not match by keyword only because of common words, but they still count towards its rank. Words in quotes or joined by `AND` are never treated as common. If all words to search for are common, they are all used. In a corpus that is mostly English, the common words of Spanish are still recognised.
- [ ] Of two documents with the same rank in one criterion, the one that also matches a second criterion comes first. Equal scores are ordered by document id.
- [ ] Each result names the criteria it matched and has up to 3 matching sentences for them. A match by `similar_document` alone has none.
- [ ] Matches by keyword (after the rule on common words), topic and KB entity are complete. Matches by similarity are limited to the closest 200 documents per criterion, above the configured minimum similarity.
- [ ] The example document is never in the results of its own `similar_document` criterion, and the document of an example sentence is never in the results of that `similar_sentence` criterion.
- [ ] A criterion whose topic, entity, document or sentence does not exist matches nothing and is listed in the response as missing. If it is required, the result is empty.
- [ ] An empty list, more than 20 criteria or an unknown type returns `422`. A request without a valid token returns `401`.
- [ ] The generated frontend client includes `searchDocuments`.

## Out of scope
- Any page (208 and 209).
- Leaving out common words in `GET /search/sentences`, and highlighting them (208).
- Saving a search (E13).
- Excluding criteria, including whole documents that contain a word anywhere, and filtering by document metadata.
