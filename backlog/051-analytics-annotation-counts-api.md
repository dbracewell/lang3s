status: approved
approved_by: David Bracewell
approved_hash: d95e76e72368a02557e6d770582386d5a421c0716589b015fa85dd33952a7898

# 051-analytics-annotation-counts-api Users can fetch chart-ready annotation counts from an analytics endpoint
Depends on: 050-annotation-parquet-snapshots

## User story
As a signed-in Lang3s user, I want an API that counts annotations grouped by the dimensions I choose, so that the web app can draw charts of my extractions from tidy, chart-ready rows.

## Acceptance criteria
- [ ] A new domain `services/domain/analytics/` (`schemas.py`, `repository.py`, `router.py`) uses Ibis with the DuckDB backend to read the Parquet files under `annotations/` in `analytics_data_dir` with Hive partitioning. `ibis-framework[duckdb]` is declared in `lang3s-services`. No `__init__.py` re-exports a module that imports Ibis or DuckDB.
- [ ] `GET /analytics/annotations/counts` (operation id `analyticsAnnotationCounts`) accepts one to three `group_by` values from `type`, `mapping`, `value` and `job_id`, optional `type` and `job_id` filters, and `limit` (1 to 1000, default 100). It returns `{"rows": [...]}`, where each row has one key per `group_by` column plus `count` (for example `{"type": "PERSON", "count": 12}`), sorted by `count` descending, then by the group-by columns ascending.
- [ ] An unknown `group_by` value, a repeated `group_by` value, no `group_by` value, or a `limit` outside 1 to 1000 returns 422 with an `ErrorDetail`. Values the user supplies reach the query only as Ibis literals, never as SQL strings or column names that the allowlist has not checked.
- [ ] A request without a valid JWT returns 401. Any authenticated user may call the endpoint, as with `documentsGetAll`, because documents are shared by all account holders.
- [ ] When no Parquet files exist yet, the endpoint returns 200 with `{"rows": []}`.
- [ ] DuckDB runs off the event loop (for example with `asyncio.to_thread`). Two concurrent requests both return correct results.
- [ ] Tests build small Parquet fixtures in a temporary directory and check counts, filters, sort order, `limit`, the 422 cases, the 401 case, and the empty case.
- [ ] CLAUDE.md "Backend conventions" says that Postgres queries use the SQLAlchemy expression API and that DuckDB analytics queries use the Ibis expression API.

## Out of scope
- Frontend charts and regenerating the API client (a later story).
- Hierarchical or graph-shaped responses (trees, `{nodes, links}`), time bucketing, and Arrow IPC responses.
- Writing or deleting Parquet files (story 050), and removing duplicate annotations across jobs.
- New permissions in the backend or in better-auth roles.
