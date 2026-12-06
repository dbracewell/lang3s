status: approved
approved_by: David Bracewell
approved_hash: 1d60afe6c71b6dfd2b1e63c21fa62fd5172b0894eb1ca5fe9660be685477acaa

# 088-analytics-query-annotations-and-topics Simplified single-category query endpoint for annotations and topics
Depends on: 087-analytics-remove-cooccurrence

## User story
As a Lang3s analyst, I want a single-category analytics query endpoint built on category, display and value for annotations and topics so that I can count ontology leaf names, normalized mention content and topic names without ancestor rollups.

## Acceptance criteria
- [ ] `GET /analytics/query` (operation id `analyticsQuery`) accepts `category`, optional `display`, `value`, optional repeatable `keys` (at most 50, each 1 to 255 characters), optional `aggregation` (`mean` or `sum`), and `PaginatedQuery` fields (`cursor`, `limit`), forbidding unknown parameters. Disallowed `category`/`display` or `category`/`value` pairs, `keys` on non-metadata categories, `aggregation` when `value` is not `metadata_value`, and metadata categories (until story 089) return 422 with an `ErrorDetail`.
- [ ] For `category=annotation`, `value` must be `mention_count`, `sentence_count` or `document_count`, and `display` is `ontology_node` (default), `ontology_node_content` or `normalized_content`. Annotations join directly on `mapping` to their mapped ontology node's leaf `name` with no ancestor rollup and no unmapped (null) annotations.
- [ ] For `annotation`, `ontology_node` displays the leaf `name`, `ontology_node_content` displays leaf `name`, space-double-colon-space, and `normalized` (for example `Person :: BARACK OBAMA`), and `normalized_content` displays `normalized` (keeping only mapped annotations so raw sentence rows from rebuilds are excluded). Rows with null or empty `normalized` are skipped in both content modes.
- [ ] For `category=topic`, `display` must be `topic_name` (default) and `value` must be `sentence_count` or `document_count`, reading `sources.sentence_topics` and grouping by `topic_name`.
- [ ] The response is a `PaginatedResponse` of `{"display": ..., "value": ...}` items sorted by `value` descending then `display` ascending, counting distinct mentions, sentences or documents per `display` through `DuckDBRunner`. Missing snapshot files return an empty list with `total` 0, and unauthenticated requests return 401.
- [ ] Backend tests use Parquet fixtures and mocked ontology data to cover every `annotation` and `topic` display/value combination, no ancestor rollup, null/unmapped exclusion, sorting, pagination, empty snapshots, 422 cases and 401.

## Out of scope
- Metadata categories (stories 089 and 090).
- Ontology node filtering (`nodes`), removing `GET /analytics/counts` (story 091), and frontend changes.
