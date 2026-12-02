status: approved
approved_by: David Bracewell
approved_hash: 493795db07820c5438c2eb66e5ac60e76628d937ea7ce92f1a5e9b49d2c79547

# 066-analytics-ontology-rollup-depth Users can roll counts up to a level of the ontology
Depends on: 064-analytics-counts-by-ontology-node

## User story
As a Lang3s analyst, I want to roll up counts grouped by ontology node to a chosen level, so that I can compare broad categories such as Person and Organization before looking at their subtypes.

## Acceptance criteria
- [ ] `GET /analytics/annotations/counts` accepts an optional `node_depth`, an integer from 1 to 10, that is allowed only when `group_by` includes `node`. `node_depth` without `node`, or outside 1 to 10, returns 422 with an `ErrorDetail`.
- [ ] With `node_depth=2`, a row's `node` is the first two labels of the path. For example, `ALL.Entity.Person.Politician` and `ALL.Entity.Person` both count as `ALL.Entity`. Paths with fewer labels than `node_depth` keep their full path, and `null` stays `null`.
- [ ] Counts for the rolled-up node are the sums of the counts of all paths that roll up to it, sorted and limited as usual.
- [ ] Tests cover depths 1, 2 and deeper than the tree, the sums, the `null` group, and the 422 cases.

## Out of scope
- Rolling up by node ID instead of path.
- Frontend changes (story 067).
