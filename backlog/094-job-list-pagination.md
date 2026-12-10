status: approved
approved_by: David Bracewell
approved_hash: 2f1c34b3cd0fd6d30f9ebbd0f52cb0348f5d149734af198613327088bd8f83e9

# 094-job-list-pagination Paginated, sortable and filterable job list API with UTC timestamps
Depends on: none

## User story
As a Lang3s user with `job:list` permission, I want `GET /job` to return one sorted, filtered page of jobs with totals and UTC timestamps so that the job tracker page and the Python client can page through jobs without loading them all.

## Acceptance criteria
- [ ] `GET /job` takes `PaginatedQuery` parameters (`cursor`, `limit`) and returns `JobListResponse(PaginatedResponse[Job])` with `items`, `total`, `total_pages`, `next_cursor` and `previous_cursor` computed like `GET /analytics/entity_counts`. Non-admins only see their own jobs; admins see all jobs.
- [ ] `order_by` (`id`, `name`, `status`, `started_at`, `elapsed`, `progress`; default `id`) and `order` (`asc`, `desc`; default `desc`) sort in SQL with missing values last and ties broken by newest id. `status` sorts running, waiting, failed, cancelled, completed. `elapsed` runs to now for waiting or running jobs.
- [ ] `name` filters by case-insensitive substring with `%` and `_` matched literally, and `status` filters by exact status. Both apply to `total` as well as `items`.
- [ ] Unknown parameters, `offset`, invalid `order_by`, `order` or `status`, `cursor=0`, and `limit` outside 5-100 return 422 without calling the repository.
- [ ] `Job.created_at`, `started_at` and `completed_at` are normalised to UTC (naive values read as UTC, aware values converted) and serialise with a `Z` suffix in API responses and `job:update` events. The OpenAPI schema marks `started_at` and `completed_at` as nullable (`anyOf` date-time/null).
- [ ] `lang3s.client.JobService.list_jobs()` follows `next_cursor` across pages and returns every job.

## Out of scope
- Frontend changes and regenerating the frontend API client (story 095).
- Database migrations, new job types, or changes to how workers update jobs.
