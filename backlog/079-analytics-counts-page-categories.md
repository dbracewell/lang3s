status: approved
approved_by: David Bracewell
approved_hash: e05d0dcfbe4fef8ca62d028913a543579b79a8e7cf50f39fa866008cce39ac3b

# 079-analytics-counts-page-categories The counts page lets users pick a category and unit and page through results
Depends on: 077-analytics-metadata-categories

## User story
As a Lang3s analyst, I want the counts page to let me choose a category, a metadata key or ontology nodes, and a unit, and to page through the results, so that I can use the new counts endpoint without writing queries.

## Acceptance criteria
- [ ] The frontend client is regenerated, and `/analytics/counts` calls `analyticsCounts` instead of `analyticsAnnotationCounts`. The `group_by` checkboxes, the "Depth" field and the `type` filter are removed.
- [ ] A "Category" select offers Ontology nodes, Annotation metadata, Sentence metadata and Document metadata. A "Unit" select offers Mentions, Sentences and Documents, and disables the units the category does not allow (story 074 table). Changing the category to one that does not allow the selected unit selects the finest allowed unit.
- [ ] For a metadata category, a "Key" select lists the registered metadata names of the matching source from `metadataGetBySource`, and no request is sent until a key is chosen. For Ontology nodes, the user chooses "All nodes" or enters one or more node paths, each validated with the API's path rule, with inline messages and no request while any path is invalid.
- [ ] The table shows `label`, `item` (when it differs from `label`) and `count`, rendered as text, never with `{@html}`. Previous and next buttons follow `previous_cursor` and `next_cursor`, the page shows "Page X of Y" from `total_pages`, and changing any choice returns to the first page.
- [ ] A 404 shows "No ontology node or metadata key has that name." Other errors keep the existing generic message. An empty result shows "No results."
- [ ] Browser component tests mock the API and cover each category, the unit disabling and fallback, the key list, node path validation, paging, resetting to the first page, the 404 message and the empty state. `pnpm run mutate` passes for the changed files.

## Out of scope
- Topics, until story 078 is done.
- A tree picker for nodes, and charts.
