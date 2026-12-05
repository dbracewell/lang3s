status: approved
approved_by: David Bracewell
approved_hash: 32ea61c8e11dc95b2a79fb2e3e85efb1418c2b5a11adbb4ef6dce4480329505e

# 080-analytics-cooccurrence-page-two-axis The co-occurrence heatmap pages along both axes
Depends on: 079-analytics-counts-page-categories

## User story
As a Lang3s analyst, I want to choose a category for each heatmap axis and page through rows and columns separately, so that I can explore large co-occurrence matrices, such as ontology nodes against document sources.

## Acceptance criteria
- [ ] `/analytics/cooccurrence` calls `analyticsCooccurrence` instead of `analyticsAnnotationCooccurrence`. The `by`, `top` and `type` fields are removed.
- [ ] Each axis has its own Category, Key and node controls, reusing the story 079 components and validation. One "Unit" select offers only the units that both axis categories allow, and falls back to the finest allowed unit when a category change makes the selected unit invalid. The "Minimum count" field is kept.
- [ ] The heatmap draws the current row page down the side and the current column page across the top, labelled with `label`. A missing cell shows as 0. Labels and tooltips are rendered as text, never with `{@html}`.
- [ ] Row paging controls (previous, next, "Rows X of Y") change only `row_cursor`, and column paging controls ("Columns X of Y") change only `col_cursor`. Changing any other choice returns both axes to their first page.
- [ ] A 404 shows "No ontology node or metadata key has that name." Other errors keep the existing generic message. When either axis is empty, the page shows "No results."
- [ ] Browser component tests mock the API and cover different categories on each axis, the shared unit options and fallback, the heatmap with missing cells, paging each axis independently, resetting to the first page, the 404 message and the empty state. `pnpm run mutate` passes for the changed files.

## Out of scope
- Topics, until story 078 is done.
- Sorting the axes other than by count, and exporting the matrix.
