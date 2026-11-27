status: approved
approved_by: David Bracewell
approved_hash: d7da80ff35611f008c2d6afa536ec1b667618a767555433746389bc0a9a1a558

# 030-pagination-bounds Paged API routes reject oversized pages and invalid cursors
Depends on: none

## User story
As a Lang3s operator, I want paged API requests to have a maximum page size and a valid cursor so that one request can't load a whole table into memory or crash with a 500.

## Acceptance criteria
- [ ] `PaginatedQuery.limit` accepts 5 to 100 inclusive. `?limit=101` on `/doc` returns 422 and runs no query.
- [ ] `PaginatedQuery.cursor` must be at least 1. `?cursor=0` and `?cursor=-3` return 422, not 500. Omitting it still returns the first page.
- [ ] The OpenAPI schema for `limit` and `cursor` states these bounds.
- [ ] The single-document route is served at `/doc/{document_id}`, not `/doc/doc/{document_id}`, and the frontend API client is regenerated.
- [ ] Services tests cover each criterion above.

## Out of scope
- Switching to keyset pagination.
- Per-document access control (documents are shared with all accounts).
