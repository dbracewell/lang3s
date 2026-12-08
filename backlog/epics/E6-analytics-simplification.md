# E6 Analytics simplification

## Goal
Simplify `services/domain/analytics/` to a single-category `GET /analytics/query` endpoint built around five categories (`annotation`, `topic`, `annotation_metadata`, `sentence_metadata`, `document_metadata`), each with a `display` and a `value`, and remove co-occurrence from the backend.

## What stays untouched
The snapshot, rebuild, runner, and source-loading layers already store everything the simplified queries need (`normalized`, `mapping`, `metadata_json`, and `topic_name`), so no snapshot schema or storage format changes are required:
- `generations.py`
- `snapshots.py`
- `export.py`
- `rebuild.py`
- `runner.py`
- `sources.py`

## What gets simplified
Changes are confined to `schemas.py`, `queries.py`, `repository.py`, and `router.py`:
- **Remove co-occurrence:** Remove `GET /analytics/cooccurrence`, `CooccurrenceQuery`, `CooccurrenceCell`, `CooccurrenceResponse`, `cooccurrence_cells`, and dual-axis `_Axis` machinery.
- **Direct ontology leaf join:** Remove ontology ancestor rollup, `nodes` filtering, `expand_paths`, and zero-count padding. Join `annotations.mapping` directly to the mapped ontology node's leaf `name`, excluding unmapped (null) annotations.
- **Normalized content & ` :: ` separator:** Fix the story 086 content behaviour by reading `annotations.normalized` (coref-resolved normalized content) instead of `annotations.value` (raw annotation label), and separate composite displays with ` :: `.
- **Metadata grouping, `keys`, and value aggregation:** Group metadata results by the chosen `display` (fixing story 086 where `show=key` returned duplicate rows with the same label), accept optional/repeatable `keys` (omitted = all registered keys for that source), and support `value=metadata_value` for numeric (`int`, `float`) and `boolean` metadata aggregated by `mean` (default) or `sum`.

## Category, Display, and Value matrix
| Category | Allowed `display` (first = default) | Allowed `value` | `keys` |
| --- | --- | --- | --- |
| `annotation` | `ontology_node`, `ontology_node_content`, `normalized_content` | `mention_count`, `sentence_count`, `document_count` | not allowed |
| `topic` | `topic_name` | `sentence_count`, `document_count` | not allowed |
| `annotation_metadata` | `metadata_value`, `metadata_name`, `metadata_name_value` | `mention_count`, `sentence_count`, `document_count`, `metadata_value` | optional (all registered for source) |
| `sentence_metadata` | `metadata_value`, `metadata_name`, `metadata_name_value` | `sentence_count`, `document_count`, `metadata_value` | optional (all registered for source) |
| `document_metadata` | `metadata_value`, `metadata_name`, `metadata_name_value` | `document_count`, `metadata_value` | optional (all registered for source) |

## Response shape
`AnalyticsResponse` (`PaginatedResponse[AnalyticsItem]`) where `AnalyticsItem` has `display: str` and `value: int | float`, ordered by `value` descending then `display` ascending.

## Stories
- `087-analytics-remove-cooccurrence`: Remove `GET /analytics/cooccurrence`, co-occurrence schemas, query builders, repository methods, and co-occurrence backend tests.
- `088-analytics-query-annotations-and-topics`: Add `GET /analytics/query` with `annotation` (leaf `ontology_node`, `ontology_node_content`, `normalized_content`) and `topic` (`topic_name`) support.
- `089-analytics-query-metadata-counts`: Add count queries (`mention_count`, `sentence_count`, `document_count`) for the three metadata categories with optional `keys` and display-level grouping.
- `090-analytics-query-metadata-values`: Add `value=metadata_value` (`mean` and `sum` aggregation) for numeric and boolean metadata fields.
- `091-analytics-remove-legacy-counts`: Remove the superseded `GET /analytics/counts` endpoint, legacy schemas/builders/repository helpers, and legacy counts-only tests.
- `092-analytics-frontend-simplified-query`: Regenerate the frontend API client, remove obsolete co-occurrence UI code, and update the analytics explorer for `GET /analytics/query`.

## Out of scope
- Co-occurrence queries.
- Ontology subtree filtering (`nodes`).
- Charts, visualizations, and navigation bar updates.
