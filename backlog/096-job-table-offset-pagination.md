status: approved
approved_by: David Bracewell
approved_hash: 723f8492e41b9737a568396d26752752580df7710c14d8cd1fdcbeb8adadd762

# 096-job-table-offset-pagination Job table uses the shared offset pagination component
Depends on: 095-job-tracker-page

## User story
As a Lang3s user browsing `/system/jobs`, I want the job table to page with the same `OffsetPagination` component and `offset` URL parameter as the Users and Profile pages so that paging behaves the same way across the app.

## Acceptance criteria
- [ ] The job table renders `#lib/components/offset-pagination.svelte` for its page links instead of its own `Pagination.Root` markup, with the `N jobs` count still shown beside it in the fixed footer.
- [ ] The current page is kept in the `offset` search parameter (parsed with `sanitizeOffsetParam`) instead of `page`. `GET /job` is called with `cursor = floor(offset / PAGE_SIZE) + 1`, so `?offset=20` with a `PAGE_SIZE` of 10 requests cursor 3.
- [ ] Clicking a page link sets `offset` to `(page - 1) * PAGE_SIZE` and keeps the `sort`, `dir`, `name` and `status` parameters. Changing the sort or applying filters removes `offset` (back to the first page).
- [ ] An `offset` at or past the last job (a hand-edited URL, or jobs deleted elsewhere) is replaced, without a new history entry, by the offset of the last real page once the server has answered. A missing, negative or non-numeric `offset` shows the first page.
- [ ] When all jobs fit on one page, no page links are shown, and the footer still shows the job count.

## Out of scope
- Changes to `GET /job`, the generated API client, or `offset-pagination.svelte` beyond what the job table needs (any change must keep the Users and Profile pages working unchanged).
- Redirecting old `?page=` links.
- Sorting, filtering, live updates, cancel and bulk delete behaviour, which must stay as in story 095.
