# E12 Hybrid search

## Goal
A user can search the whole corpus from one place, by keyword and by meaning, and find documents, sentences, topics and KB entities. A search can combine keywords, topics, KB entities and "similar to this" examples.

## Current behaviour (why this epic exists)
- There is no search API or search page. `/documents` filters by one exact topic name and one KB entity id. `/kb` matches names by substring.
- Postgres already has the indexes: PGroonga on `texts.content` and `text_annotations.content`, and HNSW on the embeddings of texts, annotations, topics and KB entities.
- `SearchRepository` and `TextRepository.full_text_sentence_search` hold parts of a search, but no route uses them.
- The API process never embeds text. Only the annotation worker loads `Embedder`.

## Target design
### What a search contains
A search is a list of criteria. Projects (E13) save the same list.

| Criterion | Matches a document when | Ranked by |
| --- | --- | --- |
| Text | a sentence matches the words (with `AND`, `OR`, `NOT`, brackets and quoted phrases), or is close in meaning | keyword rank and vector rank |
| Topic | a sentence is assigned to the topic | number of matching sentences |
| KB entity | a mention is linked to the entity | number of mentions |
| Similar document | its embedding is close to that document's | similarity |
| Similar sentence | it has a sentence close to that sentence | similarity |

- **Combining:** each criterion gives a ranked list, and the lists are merged with reciprocal rank fusion (RRF), which needs no score calibration. By default a document may match any criterion, and matching more of them ranks it higher. A criterion can be marked as required.
- **Sentences first:** text is searched in sentences, and documents take their rank from their best sentences. Every document result can then show why it matched. This also avoids favouring long documents, because PGroonga does not adjust for length.
- **How many results:** keyword, topic and entity matches are complete. Meaning-based matches are the closest ones above a minimum similarity, up to a fixed limit, because every document is somewhat similar to every query.
- **Topics and KB entities** are also results: they are found by name, alias and embedding, and can be added to the search as criteria.

### Keyword ranking
Tested on 2026-12-31 with PGroonga 4.1.1 in our own Postgres image, on a hash-partitioned table like `text_annotations`:

| Finding | Consequence |
| --- | --- |
| The default score only counts occurrences: "minister" four times beats a sentence with both "zeppelin" and "minister" | Do not use the default score |
| `scorer_tf_idf` puts the sentence with both words first and works across partitions | Use it. It is close to BM25, but has no length adjustment |
| Japanese, phrases in quotes and upper case match correctly | No change needed |
| "minist" matches "minister", because the current tokenizer splits words into letter pairs | Short words will match inside longer ones. Compare a word-based tokenizer in 205 |
| Unbalanced quotes and unknown columns return no rows, not an error | Still escape the input, so that operators in it do nothing unexpected |

PGroonga also handles `OR`, exclusion and brackets correctly across partitions, but reads `AND` and `NOT` as words. The API therefore parses the query itself (204).

### Query embeddings
- The API loads `Embedder` once and runs it outside the event loop. This adds the embedding model's memory to the API process.
- The old search head was removed in 196 because of its training data, not because the need went away. Users type short lower-case fragments. 205 measures whether the main model handles those badly before anyone trains a new head.

## Stories (in order)
- 204-sentence-search-api: hybrid search over sentences, with highlighted matches.
- 205-search-relevance-check: compare keyword, vector and hybrid search on MIRACL (en, es, ja; Apache 2.0), including short lower-case queries. Decides the tokenizer, the minimum similarity and whether a search head is needed.
- 206-document-search-api: search documents by a list of criteria, with the sentences that matched.
- 207-topic-and-entity-search-api: find topics and KB entities by name, alias or meaning.
- 208-search-page: search box in the navigation bar and a results page with documents, sentences, topics and KB entities.
- 209-search-criteria-builder: add, remove and require topics, KB entities and text on the search page. The URL holds the search.
- 210-find-similar: "Find similar" on a document and on a sentence in the document viewer.

204 and 207 do not depend on each other. If 205 calls for a search head, that becomes its own story.

## Decisions (2026-12-31)
- Postgres does all the searching. A true BM25 extension or a separate search engine would mean another image or service to run, and is reconsidered only if 205 shows that keyword ranking is the weak part.
- Everyone with an account can search all documents, as documents are shared.

## Out of scope
- Chat or generated answers. They can build on 206 later.
- A reranking model.
- Filtering by document metadata.
- Excluding criteria ("not this topic").
