status: approved
approved_by: David Bracewell
approved_hash: 476e26408d2ffade84b0711e467250c48b1c335e864a927491c0ada534560394

# 064-analytics-counts-by-ontology-node Users can count annotations by ontology node
Depends on: 056-analytics-shared-annotation-filters

## User story
As a Lang3s analyst, I want to group annotation counts by the ontology node that each annotation's mapping belongs to, so that counts follow the current ontology without reannotating documents.

## Acceptance criteria
- [ ] `group_by` of `GET /analytics/annotations/counts` accepts `node`. The value of `node` in each row is the ontology path of the node that the annotation's `mapping` is mapped to, for example `ALL.Entity.Person`. It is `null` for annotations whose mapping is not mapped.
- [ ] The ontology repository has a method that returns every mapping with its node's ID and path, using the SQLAlchemy expression API. The route reads it through the request's `AsyncSession` before the DuckDB query starts, and passes plain rows, not ORM models, to the analytics code.
- [ ] The analytics code joins those rows into the query with `ibis.memtable` (a left join on `mapping`). It never connects DuckDB to Postgres, and it never formats SQL.
- [ ] Changing a concept's mappings through the ontology API changes the next counts response, with no reannotation and no rebuild.
- [ ] When the ontology has no mappings, grouping by `node` returns one row per group with `node` as `null`.
- [ ] Tests use Parquet fixtures and a mocked ontology repository, and cover mapped, unmapped and remapped annotations, `node` combined with other `group_by` values, and the import boundaries (`pnpm run check-deps`).

## Out of scope
- Filtering by node or rolling up to a depth (stories 065 and 066).
- Frontend changes (story 067).
- Caching the mapping table between requests.
