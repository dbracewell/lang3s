status: approved
approved_by: David Bracewell
approved_hash: 1fdb616f90629b128b44ce7663274e9926ae27b9782b18169164376b1126bf5e

# 204-sentence-search-api Search sentences by keyword and meaning
Depends on: none

## User story
As an analyst, I want to search every sentence by keyword and by meaning at once so that I find relevant text even when it uses other words than I do.

## Context
Part of E12. Sentences already have a PGroonga index and an HNSW index. PGroonga's default score only counts occurrences, so `scorer_tf_idf` is used instead. Reciprocal rank fusion (RRF) adds up `1 / (60 + rank)` over the lists in which a sentence appears.

Query syntax, applied to one sentence at a time:

| Query | Finds sentences with |
| --- | --- |
| `tax budget` or `tax AND budget` | both words |
| `tax OR budget` | at least one of them |
| `minister NOT tax` | "minister" but not "tax" |
| `"prime minister"` | exactly this phrase |
| `minister (tax OR budget)` | "minister" and at least one of the others |

`NOT` binds tightest, then `AND`, then `OR`. Operators work only in capitals, so "and" and "or" in ordinary text are words. PGroonga has no `AND` or `NOT` keyword (it reads them as words), so the API parses the query itself and builds the PGroonga query from escaped terms.

## Acceptance criteria
- [ ] `GET /search/sentences` (operation_id `searchSentences`) takes `q` (1 to 500 characters, not only whitespace), `mode` (`hybrid` by default, `keyword` or `semantic`), `cursor` and `limit`. Each item has the sentence id, document id, document title, text, score, and whether it matched by keyword, by meaning or both.
- [ ] `keyword` returns every sentence that matches `q` under the syntax above, ranked by TF-IDF. PGroonga's own operators, such as `-` and `*`, have no effect.
- [ ] `semantic` returns the sentences closest to `q`, up to 200, leaving out those below a configured minimum similarity. `q` is embedded without operators and without the terms under `NOT`, and sentences that contain an excluded term are left out.
- [ ] `hybrid` merges both lists with RRF and returns each sentence once. A sentence at rank 1 in both lists comes before one that is at rank 1 in only one.
- [ ] Stopword-only sentences are never returned. Equal scores are ordered by sentence id, so that pages neither repeat nor skip a sentence.
- [ ] Each item lists the character ranges of its keyword matches as offsets into its text, not as HTML. The list is empty for a match by meaning only.
- [ ] While `q` is being embedded, the API still answers other requests. The embedding model is loaded once per process.
- [ ] If the embedding model cannot be loaded, `keyword` still works, and `hybrid` and `semantic` return `503` with a generic message.
- [ ] A search without matches returns `200` with no items. An invalid `mode`, an unclosed quote or bracket, an operator without a term, or a query that only excludes returns `422` with a message that says what is wrong, and a request without a valid token returns `401`.
- [ ] The generated frontend client includes `searchSentences`.

## Out of scope
- Any page (208).
- Changing the tokenizer or training a search head (205 decides).
- Searching documents, topics or KB entities (206 and 207).
