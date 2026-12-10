status: approved
approved_by: David Bracewell
approved_hash: 8a4945313a7aa025825cc115d832581ea9fe3089acf0ca5a74f334dcc51dbbb9

# 095-job-tracker-page Job tracker page with live status, cancel and bulk delete
Depends on: 094-job-list-pagination

## User story
As a Lang3s user with `job:list` permission, I want a `/system/jobs` page that lists jobs with live, colour-coded status, sorting, filtering, cancel and bulk delete so that I can monitor and manage long-running work without leaving the app.

## Acceptance criteria
- [ ] `@hey-api/openapi-ts` is a frontend dev dependency, and the API client under `frontend/src/lib/clients/core/` is regenerated with `pnpm --filter @lang3s/frontend codegen` against the story 094 backend, exposing the paginated `jobsListJobs` query and nullable `started_at` and `completed_at`.
- [ ] `/system/jobs` shows a table (Id, Name, Status, Start Time, Elapsed, Progress) of `PAGE_SIZE` rows per page from `GET /job`, with page links from `components/ui/pagination`. The table body scrolls while the header and pagination stay fixed. Loading, empty and error states are shown.
- [ ] Clicking a column header sorts server-side and toggles direction. A Filter dialog (Job Name, Status, Clear, Ok) filters server-side and returns to page 1. Page, sort and filters are kept in the URL.
- [ ] Status badges have a distinct colour per status. Start Time is shown in the user's local time zone. Elapsed ticks every second for running jobs. Progress shows a bar, `completed/total` and the failed count.
- [ ] Waiting and running jobs have a cancel action that sends `PUT /job` with `status: cancelled` after confirmation. Bulk Delete enters selection mode (Select All for the current page, exit, delete selected and cancel selected after confirmation) and reports successes and failures with toasts, then refetches.
- [ ] A `job:update` event patches the matching row on the current page; a new, deleted or filtered-out job triggers at most one refetch per second.

## Out of scope
- Backend changes (story 094), job creation UI, retrying jobs.
- Selecting all jobs across pages for bulk actions.
