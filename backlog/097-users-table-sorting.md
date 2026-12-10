status: approved
approved_by: David Bracewell
approved_hash: 35a8182a6e66f3866daa7f5e2de83e1ec88da9e56207a6415b84194483513cd3

# 097-users-table-sorting Sortable columns on the admin Users table
Depends on: none

## User story
As a Lang3s admin with `user:list` permission, I want to sort the `/admin/users` table by clicking its column headers, like the job table, so that I can find accounts by name, email, role or creation date.

## Acceptance criteria
- [ ] The Name, Email, Role and Created headers are buttons. Clicking an unsorted column sorts by it (ascending for Name, Email and Role; descending for Created). Clicking the sorted column toggles the direction. The sorted column shows an up or down arrow and has `aria-sort` `ascending` or `descending`; the other columns have `aria-sort="none"`.
- [ ] Sorting is server-side across all users: `listUsers` takes optional `sortBy` (`name`, `email`, `role`, `createdAt`) and `sortDirection` (`asc`, `desc`) and passes them to better-auth's `listUsers` with the existing `offset` and `PAGE_SIZE` limit. With neither given it sorts by `createdAt` descending.
- [ ] `listUsers` rejects any other `sortBy` or `sortDirection` value with a validation error, without calling better-auth, and still returns 401 or 403 without the `user:list` permission.
- [ ] The sort is kept in the `sort` and `dir` search parameters. A missing or invalid `sort` or `dir` falls back to `createdAt` and `desc`. Changing the sort removes `offset` (back to the first page), and `OffsetPagination` page links keep `sort` and `dir`.

## Out of scope
- Filtering or searching users.
- Changing the job table, the Profile page's API key table, or `offset-pagination.svelte`.
- Sorting by columns other than Name, Email, Role and Created.
