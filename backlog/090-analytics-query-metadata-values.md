status: approved
approved_by: David Bracewell
approved_hash: a351daef55811b5b18c7ee69ba8618406ea798fe0bd5abbae50aec9788f5b94f

# 090-analytics-query-metadata-values Aggregate numeric and boolean metadata values in analytics queries
Depends on: 089-analytics-query-metadata-counts

## User story
As a Lang3s analyst, I want to use `value=metadata_value` for numeric and boolean metadata fields so that I can view aggregated scores or boolean rates and totals per display label.

## Acceptance criteria
- [ ] `GET /analytics/query` accepts `value=metadata_value` for `annotation_metadata`, `sentence_metadata` and `document_metadata`, with optional `aggregation` of `mean` (default) or `sum`.
- [ ] Only `global_metadata` keys whose `data_type` is `int`, `float` or `boolean` are eligible. When `keys` is supplied, any unknown key returns 404 and any key with a non-numeric, non-boolean `data_type` (`string`, `string_array`, `date`) returns 422 with an `ErrorDetail`. When `keys` is omitted, registered keys for the source are filtered to `int`, `float` and `boolean` keys only (returning empty with `total` 0 if none exist).
- [ ] Numeric JSON values are cast to float, boolean JSON values map `true` to `1.0` and `false` to `0.0`, and missing, null, string, object and array JSON values are skipped.
- [ ] Rows are labelled by `display` (`metadata_value`, `metadata_name`, or `metadata_name_value` with ` :: `), grouped by `display`, and aggregated with `mean` (true rate between 0 and 1 for booleans) or `sum` (true count for booleans).
- [ ] Results are returned as `AnalyticsResponse` items sorted by `value` descending then `display` ascending, paginated via `PaginatedQuery`, run through `DuckDBRunner`, and return empty on missing snapshots.
- [ ] Backend tests cover `int`, `float` and `boolean` metadata across all three metadata categories, `mean` and `sum`, all three displays, omitted vs explicit keys, non-numeric JSON skipping, 404 and 422 cases.

## Out of scope
- Additional aggregations (min, max, percentiles) or date metadata values.
- Removing `GET /analytics/counts` (story 091) and frontend changes.
