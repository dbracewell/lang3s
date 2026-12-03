status: approved
approved_by: David Bracewell
approved_hash: 86d1c51340b39ee8b7ed3608acf8c808bdfb879bbd6d254d047e214447d2bd31

# 069-analytics-cooccurrence-heatmap-page Users can explore co-occurrence as a heatmap on a test page
Depends on: 068-analytics-cooccurrence-api

## User story
As a signed-in Lang3s user, I want a page that shows annotation co-occurrence as a heatmap, so that I can check the co-occurrence API end to end and see which items appear together.

## Acceptance criteria
- [ ] The frontend client is regenerated. Signed-in users can open `/analytics/cooccurrence` under the `(main)` layout, and the page is not added to `NAVIGATION_LINKS`. It calls `analyticsAnnotationCooccurrence` only through the generated TanStack Query options and the `client` from `#lib/api.ts`.
- [ ] The page has:
  - a `by` select (`type`, `mapping` or `value`; default `value`);
  - `top` (1 to 200, default 50);
  - `min_count` (at least 1, default 1);
  - an optional `type` filter.
  A zod schema in `features/analytics/schemas.ts` validates these inputs. An invalid value shows an inline message next to its field, and no request is sent until it is fixed.
- [ ] The heatmap is symmetric. Its rows and columns are the items in the response, in the same order on both axes (by total co-occurrence count, then alphabetically). Each cell for `item_a` and `item_b` shows that pair's count in both positions, and pairs not in the response are empty.
- [ ] Each cell has an accessible label of the form "PERSON and ORG: 12", and the same counts are available as a table for screen readers.
- [ ] Item labels are rendered as text, never with `{@html}`. A test shows that an item named `<img src=x onerror=alert(1)>` appears as literal text and adds no element.
- [ ] While loading, the page shows a spinner. With no rows, it shows "No co-occurring annotations found." On failure, it shows a generic error message and not the response body.
- [ ] The heatmap is a component in `src/lib/features/analytics/components/`, and the route file only composes the feature. Browser component tests mock the API and cover the criteria above. `pnpm run mutate` passes for the changed files.

## Out of scope
- Chord or network charts.
- Clicking a cell to see the sentences behind it.
- Saving the selection in the URL.
