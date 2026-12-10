status: approved
approved_by: David Bracewell
approved_hash: 4c5d13c5fbd5eb992b751f727e5ca28190f3cc7a87984433cf295d4642420f4a

# 098-metadata-table-sorting-pagination Sortable, paged metadata table
Depends on: none

## User story
As a Lang3s user on `/system/metadata`, I want to sort the metadata table by clicking its column headers and page through it with the shared `OffsetPagination` component, like the Users and job tables, so that I can find a definition when there are many.

## Acceptance criteria
- [ ] The Source, Name, Data Type and Formatter headers are buttons. Clicking an unsorted column sorts ascending by it; clicking the sorted column toggles the direction. The sorted column shows an up or down arrow and has `aria-sort` `ascending` or `descending`; the other sortable columns have `aria-sort="none"`. Ties are broken by Source, then Name, ascending.
- [ ] Sorting and paging happen in the browser over the full `GET /metadata` response, so the order covers every definition, not just the visible page. A missing formatter sorts as an empty string.
- [ ] The sort is kept in the `sort` (`source`, `name`, `dataType`, `formatter`) and `dir` (`asc`, `desc`) search parameters. A missing or invalid `sort` or `dir` falls back to `source` and `asc`. Changing the sort removes `offset` (back to the first page).
- [ ] The table shows at most `PAGE_SIZE` rows, starting at the `offset` search parameter (parsed with `sanitizeOffsetParam`), and renders `#lib/components/offset-pagination.svelte` below it. Page links keep `sort` and `dir`, and the `edit` dialog parameters still open the dialog.
- [ ] Deleting the last row on the last page shows the new last page. An `offset` past the last row is replaced, without a new history entry, by the last page's offset. When all definitions fit on one page, no page links are shown.

## Out of scope
- Changes to the metadata backend, the generated API client, or `offset-pagination.svelte`.
- Filtering or searching metadata.
- The metadata dialog and delete button behaviour.
