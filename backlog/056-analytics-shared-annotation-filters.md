status: approved
approved_by: David Bracewell
approved_hash: cec2ae8421319e2a8d6120f97e384eb2b29cad2c1c3a00b0ddc77e1fd9b9d7e9

# 056-analytics-shared-annotation-filters Analytics endpoints share one set of annotation filters
Depends on: 055-analytics-query-runner

## User story
As a Lang3s developer, I want the annotation filters defined and applied in one place, so that a filter added once works the same way on every analytics endpoint.

## Acceptance criteria
- [ ] `services/domain/analytics/schemas.py` has an `AnnotationFilter` Pydantic model with the optional `type` and `job_id` filters, with the same validation as today (`job_id` from 1 to 2147483647). `AnnotationCountsQuery` extends it, and the OpenAPI parameters of `analyticsAnnotationCounts` are unchanged.
- [ ] `sources.annotations(con, root, filters)` applies every field of `AnnotationFilter`, using Ibis literals only. `AnalyticsRepository.annotation_counts` applies no filters of its own.
- [ ] Unit tests call `sources.annotations` on small Parquet fixtures and check each filter alone, both together, and no filter.
- [ ] A test adds a field to a subclass of `AnnotationFilter`, and shows that a filter field with no matching column is rejected, so a new filter cannot be silently ignored.
- [ ] The existing tests for story 051 pass unchanged.

## Out of scope
- New filters (stories 065 and later add them).
- Removing `job_id` (story 057).
