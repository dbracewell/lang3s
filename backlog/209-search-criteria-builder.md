status: approved
approved_by: David Bracewell
approved_hash: 2eefea656ece900fba5b26cfc54939a751fd6257e86e57d6b28a918f0d3c2228

# 209-search-criteria-builder Build a document search from several criteria
Depends on: 206-document-search-api, 207-topic-and-entity-search-api, 208-search-page, 223-common-words-in-name-search

## User story
As an analyst, I want to combine text, topics and KB entities in one search, and mark the ones a document must match, so that I can narrow a broad question down to the documents that matter.

## Context
Part of E12. `POST /search/documents` already takes 1 to 20 criteria, each of which can be required (206). The page `/search` (208) only sends the text of the search box. Projects (E13) will save the list that is built here.

The criteria are shown as a list above the tabs. The text of the search box is one of them. The others are added in two ways:

- **From a field above the results.** While the user types, it suggests topics and KB entities with a matching name, and offers to add what was typed as text.
- **From a result.** Each result in the Topics and Entities tabs has a button that adds it.

| Tab | Searches with |
| --- | --- |
| Documents | all criteria |
| Sentences, Topics, Entities | only the text of the search box, because their APIs take nothing else |

Suggestions search by words only (`mode=keyword`), which is fast enough for typing and does not need the embedding model. The URL holds the id of a KB entity, and the page looks up its name.

## Acceptance criteria
- [ ] The user can add topics, KB entities and further texts from the field and from results, as described above. Adding a criterion that is already in the list changes nothing. At 20 criteria, the page says that the limit is reached and adds no more.
- [ ] Suggestions show whether each is a topic or a KB entity, and the type of the entity. They are requested only after a short pause in typing, and an older response never replaces a newer one. If they fail, text can still be added.
- [ ] Each criterion shows its kind and its text or name, and can be removed or marked as required. The page explains that documents must match all required criteria, and that the others then only affect the order.
- [ ] The URL holds all criteria and which are required, so that reloading, sharing a link and the back button show the same search. Links from 208 (`?q=`) still work, and invalid criteria in a URL are ignored. Any change to the criteria goes back to page 1 and keeps the tab.
- [ ] On `/search`, a new query in the search box replaces only its own text and keeps the other criteria. On other pages it starts a new search. One button removes all criteria.
- [ ] A search without text in the search box works. The three other tabs then say that they need text. If there are other criteria, these tabs say that they use only the text.
- [ ] Each document shows which criteria it matched, if there is more than one.
- [ ] A topic or KB entity that no longer exists is marked as not found in the list. If it is required, the page says that this is why there are no results.
- [ ] A syntax error is shown at the text that caused it. The choice to search by words only applies to all texts.
- [ ] Adding, removing and requiring criteria, and choosing a suggestion, work with the keyboard and have accessible names.

## Out of scope
- Similar documents and sentences as criteria (210).
- Saving a search (E13).
- Excluding criteria, and filtering by document metadata.
- Using topics or KB entities to narrow the Sentences, Topics and Entities tabs.
- Any change to the APIs.
