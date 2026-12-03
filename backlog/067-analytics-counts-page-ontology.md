status: approved
approved_by: David Bracewell
approved_hash: 93ca734453c9b82b63e80362ae1234ebdce1e7806a4a0b86bb64687d4ec725be

# 067-analytics-counts-page-ontology The counts test page offers ontology grouping, filtering and roll-up
Depends on: 065-analytics-ontology-subtree-filter, 066-analytics-ontology-rollup-depth

## User story
As a signed-in Lang3s user, I want the analytics counts test page to group, filter and roll up by ontology node, so that I can check the ontology-aware API end to end.

## Acceptance criteria
- [ ] The frontend client is regenerated, and `node` is a new `group_by` checkbox on `/analytics/counts`. Its column is placed after the other options in the API's fixed order, and the existing rules for at most three `group_by` options still apply.
- [ ] The page has an optional "Node" text filter, validated with the same path rule as the API: labels of letters, digits and `_` separated by `.`, at most 255 characters.
- [ ] The page has an optional "Depth" filter (a whole number from 1 to 10), which is enabled only while `node` is selected.
- [ ] Both new fields are validated by the zod schema in `features/analytics/schemas.ts`, show inline messages next to the field, and send no request while invalid.
- [ ] A 404 for an unknown node shows "No ontology node has that path." Other errors keep the existing generic message.
- [ ] Browser component tests mock the API and cover the new checkbox, both fields, their validation, the enabling of Depth, and the 404 message. `pnpm run mutate` passes for the changed files.

## Out of scope
- A tree picker for nodes.
- Charts.
