status: approved
approved_by: David Bracewell
approved_hash: 479ba13b57f14dc53d96918bba8f35cb9deb36ba45e557986ef6deaa37248657

# 089-analytics-query-metadata-counts Metadata category count queries grouped by display
Depends on: 088-analytics-query-annotations-and-topics

## User story
As a Lang3s analyst, I want to query mention, sentence and document counts for annotation, sentence and document metadata grouped by metadata name, value, or both so that I can summarize metadata across one or more keys.

## Acceptance criteria
- [ ] `GET /analytics/query` accepts `annotation_metadata` (`mention_count`, `sentence_count`, `document_count`), `sentence_metadata` (`sentence_count`, `document_count`) and `document_metadata` (`document_count`), reading `sources.annotations`, `sources.sentences` and `sources.documents` respectively. Disallowed category/value pairs and `value=metadata_value` (until story 090) return 422 with an `ErrorDetail`.
- [ ] When `keys` is supplied, every key is checked against `global_metadata` for the category's `MetadataSource` before DuckDB runs; any unknown key returns 404 with an `ErrorDetail`, and duplicate keys are de-duplicated. When `keys` is omitted, all registered `global_metadata` keys for that source are queried (if none are registered, an empty page with `total` 0 is returned without opening DuckDB).
- [ ] Each key is extracted from `metadata_json` using an RFC 6901 JSON pointer so special characters work as literal keys. String, number and boolean values become strings, arrays unnest element-wise, and missing, null, object and nested-array values are skipped.
- [ ] `display` is `metadata_value` (default), `metadata_name` or `metadata_name_value` (formatted with ` :: `, for example `lang :: en`), and results are grouped by `display` counting distinct units per `display` (so `metadata_name` returns one row per key).
- [ ] Queries run through `DuckDBRunner`, sort by `value` descending then `display` ascending, paginate with `PaginatedQuery`, return empty on missing snapshots, and require authentication (401).
- [ ] Backend tests cover all three metadata categories, all three display modes, single key, multiple keys, omitted keys, array/null/object handling, special-character keys, 404 and 422 cases.

## Out of scope
- `value=metadata_value` numeric/boolean aggregation (story 090).
- Removing `GET /analytics/counts` (story 091) and frontend changes.
