# E3 Ontology-aware analytics (Postgres reference data in queries)

## Goal
Analytics can group and filter annotations by ontology node rather than by raw `mapping` string. For example, count `Entity.Person` including all of its descendants, or roll counts up to depth 2. The results always reflect the current ontology, so editing a mapping takes effect on the next query without reannotating.

## Approach
- **Mappings resolve to at most one node.** `annotation_ontology_mappings` maps a `mapping` string to an `ontology_id`, and the ontology repository rejects a mapping already used by another concept. Each node has an `ltree` `path`.
- **Read on the event loop.** The route reads the mapping table through the normal `AsyncSession`, via a new ontology repository method `mapping_nodes() -> list[(mapping, ontology_id, name, path)]`. This happens before a DuckDB slot is taken.
- **Join in DuckDB.** The rows are passed into the query builder as plain data (not ORM models). The builder joins them with `ibis.memtable(...)` on `mapping` using a left join, so unmapped annotations get a `null` node.
- **Rejected: DuckDB's Postgres extension** (`ATTACH` / `read_postgres`). It downloads an extension at runtime, gives DuckDB database credentials, opens unpooled connections from worker threads, and needs SQL text, which breaks the "never format SQL strings" rule.
- **Rejected: writing ontology fields into the Parquet files.** Every ontology edit would make snapshots stale.
- **Code placement.** The analytics query code takes plain rows and has no dependency on the ontology domain. The route combines the two repositories. Check `.importlinter` before choosing where the join happens.

## Stories
- 064-analytics-counts-by-ontology-node: `group_by=node` returns the ontology path; Postgres rows are joined with `ibis.memtable`.
- 065-analytics-ontology-subtree-filter: a `node` filter in `AnnotationFilter` that matches the node and its descendants.
- 066-analytics-ontology-rollup-depth: a `node_depth` roll-up.
- 067-analytics-counts-page-ontology: the test page gets a node checkbox, a node filter and a depth field.

## Out of scope
- Writing to Postgres from analytics, and joining document metadata (`metadata` domain). Document metadata could use the same pattern later.
- Caching the mapping table across requests. Revisit if the table grows past tens of thousands of rows.

## Depends on
E1 (builders take extra reference tables). Independent of E2.
