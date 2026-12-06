status: approved
approved_by: David Bracewell
approved_hash: bc072a0ea89ade3df9c0b58e253191becc5332586df196f13011559c13a1a437

# 084-analytics-pages-topic-category The counts and co-occurrence pages offer Topics as a category
Depends on: 080-analytics-cooccurrence-page-two-axis

## User story
As a Lang3s analyst, I want to pick Topics as a category on the counts and co-occurrence pages, so that I can count topics and pair them with nodes or metadata without writing queries.

## Acceptance criteria
- [ ] The "Category" select on `/analytics/counts`, and on both axes of `/analytics/cooccurrence`, offers "Topics" after "Ontology nodes" and the metadata categories, and selecting it sends `category=topic` (or `row_category`/`col_category=topic`) with no `key` and no `nodes`.
- [ ] With Topics selected, the Key select and the node path controls are hidden. The Unit select allows only Sentences and Documents, and a selected Mentions falls back to Sentences.
- [ ] On the co-occurrence page, Topics on one axis with Document metadata on the other leaves only Documents selectable, following the existing shared-unit rule.
- [ ] Topic rows and heatmap headers show the topic name (`label`) only, never the topic id, rendered as text and never with `{@html}`.
- [ ] Browser component tests mock the API and cover selecting Topics on each page, the hidden controls, the unit fallback, the shared-unit rule and the label-only display. `pnpm run mutate` passes for the changed files.

## Out of scope
- Any backend change; `GET /analytics/counts` and `GET /analytics/cooccurrence` already accept `topic`.
- Changing how topics are computed or stored.
