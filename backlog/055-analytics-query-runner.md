status: approved
approved_by: David Bracewell
approved_hash: b2da7c91ca5ba03ddfed4251e2003063d60a5d90166a70d1ad12da0d1b5edf0f

# 055-analytics-query-runner Analytics queries share one DuckDB runner and pure Ibis builders
Depends on: 053-analytics-query-resource-limits

## User story
As a Lang3s developer, I want the DuckDB plumbing for analytics queries in one place and each query written as a pure Ibis function, so that adding a new analytics query takes one builder, one schema and one route instead of copying the concurrency and error handling.

## Acceptance criteria
- [ ] `services/domain/analytics/runner.py` has a `DuckDBRunner` with `async def run(fn)`. `fn` takes an Ibis DuckDB backend and returns a value, and `run` returns that value. `run` applies all the behaviour from story 053: concurrency slots, the worker thread, a slot kept until the thread ends even when the caller is cancelled, `threads` and `memory_limit`, out-of-memory mapped to `ServiceUnavailableException`, and the connection always disconnected.
- [ ] `ibis.duckdb.connect` is called only in `runner.py`. A test checks this by searching the `analytics` package source.
- [ ] `services/domain/analytics/sources.py` has `annotations(con, root)`. It returns the published annotations as an Ibis table, or `None` when no Parquet files exist.
- [ ] `services/domain/analytics/queries.py` has `counts(table, group_by, limit)`. It returns an Ibis expression and does no I/O. Unit tests build the input with `ibis.memtable` and check the grouping, the sort order (`count` descending, then the group columns ascending with nulls last) and `limit`.
- [ ] `AnalyticsRepository.annotation_counts` composes the runner, `sources.annotations` and `queries.counts`, and has no slot, thread or connection code of its own.
- [ ] The existing tests for stories 051 and 053 pass without changes to their files, and the API response for every request they make is unchanged.

## Out of scope
- New endpoints, filters or response fields.
- Caching results or keeping connections open across requests.
- Changes to the Parquet layout (story 057 and later).
