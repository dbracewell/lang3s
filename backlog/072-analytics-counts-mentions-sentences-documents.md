status: approved
approved_by: David Bracewell
approved_hash: ddc149b7067e4259b987865e306f52855822ddb02ea8cefc1a5d2aa1def54038

# 072-analytics-counts-mentions-sentences-documents Counts show mentions, sentences and documents for mapped annotations only
Depends on: 066-analytics-ontology-rollup-depth

## User story
As a Lang3s analyst, I want each counts row to show how many mentions, sentences and documents an entity appears in, and to see only annotations mapped to the ontology when I group by node, so that I can tell widespread entities from ones repeated in a few documents without an empty-type row in the way.

## Acceptance criteria
- [ ] `GET /analytics/annotations/counts` returns, for each row, the `group_by` columns followed by `mention_count` (annotations), `sentence_count` (distinct `document_id` and `sentence_id` pairs) and `document_count` (distinct `document_id`), all JSON integers. Rows no longer have a `count` key.
- [ ] The same `sentence_id` in two documents counts as two sentences, repeated mentions in one sentence count as one, and ids containing `:` (`"a:b"` and `"c"` versus `"a"` and `"b:c"`) never merge two sentences.
- [ ] Rows are sorted by `mention_count` descending, then by the `group_by` columns ascending with nulls last, and `limit` applies after sorting.
- [ ] When `group_by` includes `node`, annotations whose `mapping` is null or not mapped to an ontology node are left out, so no row has a null `node`. With no mappings at all, the response has no rows. This replaces the null-node behaviour of story 064 (AC5) and story 066 (null stays null).
- [ ] With `node_depth`, unmapped annotations are also left out, and the rolled-up counts sum only mapped annotations.
- [ ] Co-occurrence (`GET /analytics/annotations/cooccurrence`) is unchanged, and grouping without `node` still keeps null groups.

## Out of scope
- Frontend changes to show the new columns.
- Renaming `value` or `node` to entity-specific names.
- Changes to the snapshot schema or co-occurrence.
