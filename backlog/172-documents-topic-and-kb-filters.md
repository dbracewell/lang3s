status: approved
approved_by: David Bracewell
approved_hash: fbb7f833e176b8c71fff77339c77faec0d1565c54668e20489a91ed4117d4814

# 172 Filter documents by topic and KB entity
Depends on: 171-corpus-overview-page

## User story
As an analyst, I want to open the documents about a topic or a KB entity so that I can go from the overview to the text behind it.

## Acceptance criteria
- [ ] `GET /doc` accepts an optional `topic` (a topic name of 1 to 255 characters) and returns only documents with at least one sentence assigned to a topic with exactly that name. If several topics share the name, documents of all of them are returned.
- [ ] `GET /doc` accepts an optional `kb_id` and returns only documents with at least one mention linked to that KB entity.
- [ ] When both are given, a document must match both, though not in the same sentence. Each document appears once, and `total` counts the filtered documents.
- [ ] A topic name or `kb_id` that does not exist returns `200` with no items and a `total` of `0`. An empty or too long `topic`, or a `kb_id` that is not a positive integer, returns `422`.
- [ ] Without filters, `GET /doc` returns the same documents in the same order as before.
- [ ] `/documents` reads `topic` and `kb_id` from the URL, shows each active filter with a button to clear it, and updates the heading to the filtered total. Invalid URL values are ignored.
- [ ] A filter that matches nothing shows a message and a button to clear the filters.
- [ ] Each bar in the overview's top topics panel opens `/documents` filtered by that topic. Topic names containing `&`, `#` or spaces arrive unchanged.
- [ ] The KB entity profile page has a link that opens `/documents` filtered by that entity.

## Out of scope
- A topic picker or entity picker on the documents page.
- Highlighting the matching sentences in the document viewer.
- A topic detail page.
