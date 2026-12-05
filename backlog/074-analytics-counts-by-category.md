status: approved
approved_by: David Bracewell
approved_hash: 9503ab4605e425e0b1e85b17bf0e6697c49c92f74047932cbf78be7024128c8c

# 074-analytics-counts-by-category Users can page through ontology node counts by mention, sentence or document
Depends on: 072-analytics-counts-mentions-sentences-documents

## User story
As a Lang3s analyst, I want one counts endpoint where I choose a category and whether to count mentions, sentences or documents, with results in pages, so that I can browse every ontology node instead of a fixed top list.

## Acceptance criteria
- [ ] `GET /analytics/counts` (operation id `analyticsCounts`) accepts `category` (required), `unit` (required: `mention`, `sentence` or `document`), `key` (optional), `nodes` (optional, repeatable, at most 50, each matching the `AnnotationFilter.node` pattern), and `cursor` and `limit` with the bounds of `PaginatedQuery`. Unknown parameters or invalid values return 422 with an `ErrorDetail`.
- [ ] `category`, `key` and `nodes` form a reusable `CategorySpec` with one table of allowed units: `node` and `annotation_metadata` allow all three, `topic` and `sentence_metadata` allow `sentence` and `document`, and `document_metadata` allows only `document`. A disallowed pair returns 422. In this story only `node` is accepted; the other categories return 422. `key` with `node`, or `nodes` with any other category, returns 422.
- [ ] With `category=node` and no `nodes`, there is one item per ontology node with a count above 0. A node's count includes annotations mapped to it or to any descendant, so an annotation mapped to `ALL.Entity.Person.Politician` also counts toward `ALL.Entity.Person`, `ALL.Entity` and `ALL`. Unmapped annotations are not counted.
- [ ] With `nodes`, only those nodes are returned, each counted with its descendants, and a listed node with no annotations is returned with a count of 0. A path that names no ontology node returns 404 with an `ErrorDetail`.
- [ ] `unit=mention` counts annotations, `unit=sentence` counts distinct `document_id` and `sentence_id` pairs (keyed as in story 072), and `unit=document` counts distinct `document_id` values. A unit counts once per node, even when several of its annotations fall in the node's subtree.
- [ ] The response is a `PaginatedResponse` whose items are `{"item": ..., "label": ..., "count": ...}`. For nodes, `item` is the node path and `label` is the node name. Items are sorted by `count` descending, then `item` ascending. `total` is the number of items across all pages, `total_pages` is `total` divided by `limit` rounded up, and a cursor past the last page returns no items with `next_cursor` null.
- [ ] The ontology (node id, path, name and mappings) is read once through the request's `AsyncSession` before the DuckDB query and joined with `ibis.memtable`. The query is a pure Ibis builder in `queries.py`, built on a unit table (one row per item and counted unit) that later categories and co-occurrence reuse, and it runs through the shared runner, so the story 053 limits apply.
- [ ] When no Parquet files exist, the response has no items and `total` is 0. A request without a valid JWT returns 401.
- [ ] Tests use Parquet fixtures and a mocked ontology repository, and cover all three units, ancestor counts, a unit counted once per node, `nodes` with a zero-count node, 404, the 422 cases, sorting, page boundaries, the empty case and 401.

## Out of scope
- Other categories (stories 077 and 078) and co-occurrence (story 075).
- Filters such as `type`, and `node_depth`.
- Removing `GET /analytics/annotations/counts` (story 081) and frontend changes (story 079).
