status: approved
approved_by: David Bracewell
approved_hash: 59b091bbb5f50f977cc43c92758c5714eee1a2ba3105d09ce70b221868d621b2

# 054-analytics-counts-test-page Users can explore annotation counts in a table on a test page
Depends on: 051-analytics-annotation-counts-api

## User story
As a signed-in Lang3s user, I want a simple page where I choose how to group and filter annotation counts and see the result as a table, so that I can check the analytics API end to end before we build charts on it.

## Acceptance criteria
- [ ] The generated API client (`pnpm --filter @lang3s/frontend codegen`) includes `analyticsAnnotationCounts`. The page calls it only through the generated TanStack Query options and the `client` from `#lib/api.ts`.
- [ ] Signed-in users can open the page at `/analytics/counts`, under the `(main)` layout. The page is not added to `NAVIGATION_LINKS`.
- [ ] The page offers the four `group_by` options `type`, `mapping`, `value` and `job_id`. The user must keep at least one selected and can select at most three: the last selected option cannot be cleared, and unselected options are disabled while three are selected. The default is `type` alone.
- [ ] The page has an optional `type` filter (text), an optional `job_id` filter (a whole number from 1 to 2147483647), and a `limit` (1 to 1000, default 100). A zod schema in `src/lib/features/analytics/schemas.ts` validates these inputs. An invalid value shows an inline message next to its field, and no request is sent until it is fixed.
- [ ] Changing any selection or valid filter sends a new request with those parameters. `group_by` values are sent in the fixed order `type`, `mapping`, `value`, `job_id`, whatever order the user picked them in.
- [ ] Results are shown in a table with one column per selected `group_by` value, in the same fixed order, plus a `count` column. Rows appear in the order the API returns them. A `null` value is shown as `(none)`.
- [ ] Annotation values are rendered as text with Svelte's default escaping, never with `{@html}`. A test shows that a value of `<img src=x onerror=alert(1)>` appears as literal text and adds no element.
- [ ] While a request is loading the page shows a spinner. When the API returns `{"rows": []}` it shows "No annotations have been published yet." When the request fails it shows a generic error message and not the response body.
- [ ] The code lives in a new feature `src/lib/features/analytics/`, with `components/`, `schemas.ts` and an `index.ts` barrel. The route file only composes the feature. Browser component tests (`*.svelte.test.ts`) mock the API and cover the criteria above, and `pnpm run mutate` passes for the changed files.

## Out of scope
- Charts or any other visualization than the table.
- Links to the page from navigation, and the existing `/analytics/explorer`, `/analytics/entities` and `/analytics/cohorts` navigation entries.
- Saving the selection in the URL or in user preferences.
- Backend changes, new permissions, pagination, and exporting results.
