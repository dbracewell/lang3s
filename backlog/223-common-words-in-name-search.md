status: approved
approved_by: David Bracewell
approved_hash: 53a47d00834bb95a9cc65427c63e502b8771382481be07b55873c0d9cb23e271

# 223-common-words-in-name-search Ignore names that are only common words
Depends on: 207-topic-and-entity-search-api, 221-common-words-in-sentence-search

## User story
As an analyst, I want a question to find only topics and KB entities that it is about so that names like "The" do not fill the results.

## Context
Part of E12, found while trying the search page (208) on real data. Search by name (207) also finds names that occur as a whole in the query: "what is the capital of france" finds France. But extraction sometimes yields "The" as an entity or as an alias, so the same question also finds "Touching the Void" and "Echo and the Bunnymen", both with the alias "The".

Sentence and document search already ignore common words (206, 221). A word is common if it occurs in more than 10% of the sentences of a language with at least 1,000 sentences. Here the same rule applies to this one kind of match, which is order 3 in the table of 207. The other kinds need all typed words, so they do not have the problem.

## Acceptance criteria
- [ ] In `GET /search/kb-entities` and `GET /search/topics`, a name or alias that consists only of common words does not match because it occurs in a longer query. The total leaves it out.
- [ ] An entity with such an alias is still found by its other names, and the name that matched is then one of those.
- [ ] A name with at least one other word still matches: "songs by the beatles" finds The Beatles.
- [ ] If the query is exactly the name, or the name is in quotes in the query, it matches as before: "the" and `songs by "the the"` find entities with these names.
- [ ] Matches by meaning do not change, and `mode=semantic` does not look up common words.
- [ ] If looking up the words takes too long, both return `503`, as sentence search does.

## Out of scope
- Changing the rule for common words or its numbers.
- Removing wrong entities or aliases from the knowledge base, or preventing them during extraction.
- Sentence and document search, and the search page.
