status: approved
approved_by: David Bracewell
approved_hash: c70c5271e0655c9313f2618f7c540cb9fb00a376b7dc3aa8c78b268246b3cb7f

# 092-analytics-frontend-simplified-query Regenerate API client and simplify frontend analytics explorer
Depends on: 091-analytics-remove-legacy-counts

## User story
As a Lang3s analyst, I want the frontend analytics explorer and generated API client updated for the simplified single-category query API so that I can explore annotations, topics and metadata displays and values without obsolete co-occurrence controls.

## Acceptance criteria
- [ ] The generated API client under `frontend/src/lib/clients/core/` is regenerated with `pnpm --filter @lang3s/frontend codegen` against the updated backend OpenAPI schema, exposing `analyticsQuery` (`analyticsQueryOptions`) and removing `analyticsCounts` and `analyticsCooccurrence`.
- [ ] Obsolete co-occurrence UI and helpers (`routes/(main)/analytics/cooccurrence/`, `CooccurrenceExplorer`, `CooccurrenceHeatmap`, `cooccurrence.ts`, `category-axis-controls.svelte`, and their tests) are removed, and `frontend/src/lib/features/analytics/index.ts` exports only the simplified explorer and `schemas.ts`.
- [ ] `frontend/src/lib/features/analytics/schemas.ts` defines the five categories (`annotation`, `topic`, `annotation_metadata`, `sentence_metadata`, `document_metadata`), their allowed `display` and `value` options and defaults, `aggregation` (`mean`, `sum`), and metadata key filtering (all registered keys for counts; only `int`, `float` and `boolean` keys when `value` is `metadata_value`), removing node-path and co-occurrence helpers.
- [ ] The `/analytics/counts` page renders `CountsExplorer` calling `GET /analytics/query` via `analyticsQueryOptions` with Category, Display (hidden for Topic), Value, Aggregation (shown only when Value is `metadata_value`), and optional Metadata key selection (all keys or chosen registered keys). Changing any control returns to page 1.
- [ ] Results render in a two-column table (`Display`, `Value`) with Previous/Next pagination, loading spinner, empty state, and error alert; `/analytics/counts` stays excluded from `NAVIGATION_LINKS`.
- [ ] Frontend unit tests (`schemas.test.ts`, `counts-page.test.ts`) and browser component tests (`counts-explorer.svelte.test.ts`) mock the API and cover all categories, displays, values, aggregations, metadata key filtering, pagination, and error states; `pnpm test`, `pnpm run lint`, `pnpm run typecheck`, and `pnpm run mutate` pass.

## Out of scope
- Adding charts or visualizations.
- Adding `/analytics/counts` to the main navigation bar, or backend changes.
