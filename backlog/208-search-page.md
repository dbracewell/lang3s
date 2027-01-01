status: approved
approved_by: David Bracewell
approved_hash: 74e31cc81da36dc5481c8d3ba8bb1cd17634f12d041774e933365c679dca94a2

# 208-search-page Search the whole corpus from one page
Depends on: 204-sentence-search-api, 206-document-search-api, 207-topic-and-entity-search-api, 221-common-words-in-sentence-search

## User story
As an analyst, I want to type a question or a few words in the navigation bar and see the matching documents, sentences, topics and KB entities so that I can find a starting point without knowing where to look.

## Context
Part of E12. All searches exist as APIs, but the app has no page for them. The page sends the same query to all four. Document search gets it as one `text` criterion, and the criteria builder (209) will add more.

The page `/search` has four tabs: Documents (shown first), Sentences, Topics and Entities. Each tab shows its number of results.

| Result | Shows | Opens |
| --- | --- | --- |
| Document | title and up to 3 matching sentences | the document |
| Sentence | the sentence and the title of its document | the document |
| Topic | name and number of documents | `/documents`, filtered by the topic |
| KB entity | name, type, the alias that matched if it is not the name, and number of documents | the entity's page |

## Acceptance criteria
- [ ] Every page has a search box in the navigation bar. Enter opens `/search` with the query. An empty query does nothing.
- [ ] The URL holds the query, the tab and the page of results, so that reloading, sharing a link and the back button show the same results. The search box shows the query of the URL.
- [ ] Each tab shows its total, its results as in the table above, best match first, and lets the user page through them. A new query starts on page 1 and keeps the tab.
- [ ] Keyword matches are highlighted in sentences, also after characters such as emoji, which JavaScript counts as two. Text from documents is never interpreted as HTML.
- [ ] A query with a syntax error shows the explanation from the API once, and no results.
- [ ] Each tab shows when it is loading, has no results or has failed. A failure in one tab does not affect the others.
- [ ] If search by meaning is unavailable, the page says so and offers to search by words only. The URL holds that choice too.
- [ ] The search box and the tabs can be used with the keyboard and have accessible names.

## Out of scope
- Adding topics, entities or examples to the search, and suggestions while typing (209).
- "Find similar", and opening a document at the sentence that matched (210).
- Saving a search (E13).
- Any change to the APIs.
