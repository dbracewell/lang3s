status: approved
approved_by: David Bracewell
approved_hash: ecfcdb76aa314fedb1aed4a43430f2465817a492ee70e521cc03d7f3b0808e6a

# 075-analytics-cooccurrence-two-axis Users can page a co-occurrence matrix along both axes
Depends on: 074-analytics-counts-by-category

## User story
As a Lang3s analyst, I want co-occurrence counts between two categories, paged separately along rows and columns, so that I can explore a large matrix one window at a time.

## Acceptance criteria
- [ ] `GET /analytics/cooccurrence` (operation id `analyticsCooccurrence`) accepts a row axis (`row_category`, `row_key`, `row_nodes`) and a column axis (`col_category`, `col_key`, `col_nodes`), each validated as a story 074 `CategorySpec`, plus `unit`, `row_cursor`, `row_limit`, `col_cursor` and `col_limit` (with the bounds of `PaginatedQuery`), and `min_count` (1 to the int64 maximum, default 1). Invalid values return 422 and unknown nodes return 404, each with an `ErrorDetail`.
- [ ] `unit` must be allowed for both axis categories by the story 074 table, otherwise 422. With `unit=mention`, a row item and a column item co-occur only when they belong to the same annotation.
- [ ] A cell's `count` is the number of units (annotations, sentences or documents) that contain both its row item and its column item. A unit counts once per cell.
- [ ] Each axis is sorted, counted and paged exactly as `GET /analytics/counts` would for that axis and `unit`, so an axis item's `count` equals its count from that endpoint. Changing `col_cursor` never changes `rows`, and changing `row_cursor` never changes `columns`.
- [ ] The response is `{"rows": ..., "columns": ..., "cells": [...]}`. `rows` and `columns` are each a `PaginatedResponse` of `{"item", "label", "count"}`. `cells` holds `{"row": ..., "column": ..., "count": ...}` only for pairs of items on the current row page and column page with `count` at least `min_count`, sorted by row position then column position.
- [ ] When both axes have the same category and `nodes`, the cells are symmetric, and an item's cell with itself equals its axis `count`.
- [ ] The query is a pure Ibis builder in `queries.py` that joins the story 074 unit tables of the two axes on the unit, and runs through the shared runner. When no Parquet files exist, both axes are empty and `cells` is empty. A request without a valid JWT returns 401.
- [ ] Tests use Parquet fixtures and a mocked ontology repository, and cover all three units, a node paired with its ancestor, paging each axis independently, `min_count`, symmetry, the 422 and 404 cases, the empty case and 401.

## Out of scope
- Association measures such as PMI or lift.
- Removing `GET /analytics/annotations/cooccurrence` (story 081) and frontend changes (story 080).
