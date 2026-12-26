status: approved
approved_by: David Bracewell
approved_hash: 07d0c38f107275e40af3800633a1ad3789af44b58e5485708de439473b84fb5b

# 170 Reusable stat tile and bar chart
Depends on: none

## User story
As an analyst, I want counts and rankings drawn in one consistent, accessible style so that I can read them at a glance on any page.

## Acceptance criteria
- [ ] `StatTile` in `frontend/src/lib/components/charts/` shows a label, a number formatted with thousands separators, and optional secondary text. When given an `href`, the whole tile is one link whose accessible name includes the label and the number.
- [ ] `BarChart` in the same folder takes items with `id`, `label`, `value`, and optional `color`, `group` and `href`. It draws one horizontal bar per item in the order given, with the label and the formatted value visible without hovering.
- [ ] Bar lengths are proportional to values on an axis that starts at zero. A list where every value is `0` renders without an error.
- [ ] A label too long for its space is shortened with an ellipsis, and the full label is shown in the tooltip on hover and on keyboard focus.
- [ ] Items with an `href` can be reached with Tab and opened with Enter. Items without one are not focusable links.
- [ ] When items have a `group`, the group name appears in the tooltip and in a legend, so colour is not the only way to tell groups apart.
- [ ] `ChartPanel` wraps any chart with a title and description, and shows exactly one of four states: a skeleton while loading, a message when empty, an error message with a Retry button that calls the `onRetry` callback, or the chart.
- [ ] `BarChart` exposes its data to screen readers as a list or table with the same labels and values as the bars.
- [ ] Labels are rendered as text. A label containing HTML markup shows its characters and creates no element.
- [ ] The components import nothing from `#lib/features/` or `#lib/clients/`, and use theme colours that change with light and dark mode.

## Out of scope
- Fetching data or adding the charts to a page (story 171).
- Vertical, stacked or grouped bars.
- Editing files in `frontend/src/lib/components/ui/`.
