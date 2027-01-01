status: approved
approved_by: David Bracewell
approved_hash: ee2ffd907b5e014c18646396aa33dc1427f2996d54b7ea0df3c69cb8b31ab868

# 221-common-words-in-sentence-search Ignore and do not highlight common words
Depends on: 206-document-search-api

## User story
As an analyst, I want a search for a question to find and highlight only what matters so that words like "the" do not fill the results.

## Context
Part of E12, and needed by the search page (208). Document search (206) already ignores common words for matching. Sentence search does not: on a sample of 106,000 English sentences, "what is the capital of france" finds 87,000 of them. Both searches highlight "the", "is" and "of" in every result.

A word is common by the rule of 206: it occurs in more than 10% of the sentences of a language with at least 1,000 sentences. Words in quotes or joined by `AND` are never common. If all words are common, they are all used.

## Acceptance criteria
- [ ] In `GET /search/sentences`, a sentence does not match by keyword only because of common words, and the total leaves such sentences out. Common words still count towards the rank.
- [ ] Words in quotes or joined by `AND` are never treated as common. If all words to search for are common, they are all used and highlighted.
- [ ] In `GET /search/sentences` and `POST /search/documents`, the ranges of a sentence leave out common words that were ignored for matching.
- [ ] In `POST /search/documents`, a word that is ignored in one text criterion but quoted in another is still highlighted in sentences that match the second one.
- [ ] Matches by meaning do not change. `mode=semantic` does not look up common words.
- [ ] If looking up the words takes too long, `GET /search/sentences` returns `503`, as document search does.

## Out of scope
- Changing the rule or its numbers.
- Topic and KB entity search (207), and the search page (208).
