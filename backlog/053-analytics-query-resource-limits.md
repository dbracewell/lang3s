status: approved
approved_by: David Bracewell
approved_hash: 97eb29b2e37237b7497d289860b7cd911a72864052bc3a40b7b664bfbbf4c121

# 053-analytics-query-resource-limits Analytics queries run within configured CPU, memory and concurrency limits
Depends on: 051-analytics-annotation-counts-api

## User story
As a Lang3s operator, I want each analytics query to use a bounded number of DuckDB threads and a bounded amount of memory, and I want only a few analytics queries to run at once, so that heavy chart requests cannot starve or crash the API process.

## Acceptance criteria
- [ ] New settings in `lang3s.core.config`: `analytics_duckdb_threads` (`ANALYTICS_DUCKDB_THREADS`, default 2), `analytics_duckdb_memory_limit` (`ANALYTICS_DUCKDB_MEMORY_LIMIT`, default `1GB`) and `analytics_max_concurrent_queries` (`ANALYTICS_MAX_CONCURRENT_QUERIES`, default 4). Each is listed, commented out, in the repo-root `.env.example`.
- [ ] Every DuckDB connection that `AnalyticsRepository` opens has `threads` and `memory_limit` set to the configured values. A test reads them back with `SELECT current_setting('threads')` and `SELECT current_setting('memory_limit')`.
- [ ] No more than `analytics_max_concurrent_queries` analytics queries run at the same time across all requests in one API process. Extra requests wait, then complete with correct results. A test with the limit set to 1 shows that two concurrent queries never overlap.
- [ ] A query that exceeds the memory limit returns a 503 `ErrorDetail` with a generic message, and the DuckDB error text is not in the body.
- [ ] Settings that are zero or negative fail config validation at startup.

## Out of scope
- Query timeouts and cancellation.
- Per-user rate limiting.
- Caching query results.
