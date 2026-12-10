status: approved
approved_by: David Bracewell
approved_hash: d596e74295d8445b6e64dc29ae5a58f77f972938dc922d3291c8f7134ec54e97

# 099-entity-list-offset-pagination Entity list uses the shared offset pagination component
Depends on: none

## User story
As a Lang3s user browsing `/analytics/entities`, I want the entity list to page with the same `OffsetPagination` component and `offset` URL parameter as the job, Users and Profile tables so that paging behaves the same way across the app.

## Acceptance criteria
- [ ] The entity list renders `#lib/components/offset-pagination.svelte` for its page links instead of its own Previous and Next buttons, with the `N total` entity count still shown beside it in the footer.
- [ ] The current page is kept in the `offset` search parameter (parsed with `sanitizeOffsetParam`) instead of `cursor`. `GET /analytics/entity_counts` is called with `cursor = floor(offset / PAGE_SIZE) + 1` and `limit = PAGE_SIZE`, so `?offset=40` with a `PAGE_SIZE` of 20 requests cursor 3.
- [ ] Clicking a page link sets `offset` to `(page - 1) * PAGE_SIZE` and keeps the `order_by` and `nodes` parameters. Changing `order_by` or the selected entity types removes `offset` (back to the first page).
- [ ] An `offset` at or past the last entity is replaced, without a new history entry, by the offset of the last real page once the server has answered. A missing, negative or non-numeric `offset` shows the first page.
- [ ] When all entities fit on one page, no page links are shown, and the footer still shows the total count.

## Out of scope
- Changes to `GET /analytics/entity_counts`, the generated API client, or `offset-pagination.svelte`.
- Redirecting old `?cursor=` links.
- Sorting, entity type selection, loading and error states, which must stay as they are.
