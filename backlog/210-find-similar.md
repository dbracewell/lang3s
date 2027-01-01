status: approved
approved_by: David Bracewell
approved_hash: 0617ef6a786fa518f7e53b0f7b0702ce972aa50c4d602d1783a22e2be2782789

# 210-find-similar Find documents similar to a document or a sentence
Depends on: 206-document-search-api, 208-search-page, 209-search-criteria-builder

## User story
As an analyst, I want to start a search from a document or a sentence I am reading, and open results at the sentence that matched, so that I can follow a lead without thinking of the right words.

## Context
Part of E12. `POST /search/documents` already accepts `similar_document` and `similar_sentence` criteria (206), but no page offers them. The list of criteria from 209 will show them next to text, topics and KB entities.

Two things are missing in the document viewer: a way to start such a search, and a way to open a document at a sentence. Today every result opens the document at the top, and the user has to look for the sentence again.

There is no API that returns a single sentence. The URL therefore holds the document of an example sentence too, and the page reads the sentence from that document.

Matches by similarity are limited to the closest 200 documents per criterion. The document of the example is never in the results of that criterion. A document that matches only `similar_document` has no matching sentences to show.

## Acceptance criteria
- [ ] The document page has a "Find similar" button for the document, and one for each sentence. Each opens the Documents tab of `/search` with that example as the only criterion.
- [ ] An example is shown in the list of criteria with its kind and the title of the document or the text of the sentence, shortened if it is long. It can be removed, marked as required and combined with other criteria, as in 209.
- [ ] The URL holds the example, so that reloading, sharing a link and the back button show the same search.
- [ ] An example that no longer exists is marked as not found, as in 209. If only its title or text cannot be loaded, the search still works.
- [ ] Each sentence in the Documents and Sentences tabs opens its document at that sentence. The sentence is scrolled into view and marked, also in a long document. The title of a document still opens it at the top.
- [ ] The link to a sentence can be shared and reloaded, and the back button returns to the results. If the sentence no longer exists, the document opens at the top without an error.
- [ ] Text from documents is never interpreted as HTML.
- [ ] The buttons and links work with the keyboard and have accessible names that say which document or sentence they belong to. The buttons on sentences do not change the layout of the text when they appear.

## Out of scope
- Finding documents similar to several selected sentences, to part of a sentence or to pasted text.
- "Find similar" on search results, topics and KB entities.
- Listing similar sentences instead of documents.
- Showing a similarity score or changing the minimum similarity.
- Any change to the APIs.
