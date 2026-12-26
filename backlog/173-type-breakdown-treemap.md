status: approved
approved_by: David Bracewell
approved_hash: 670959ebd834ce3873c8a49aff3053c0d82674c075b146e996581a134537b2a5

# 173 Entity and event type breakdown
Depends on: 171-corpus-overview-page

## User story
As an analyst, I want to see which types of entities and events make up the corpus so that I know whether it is mostly about people, places, organizations or particular kinds of activity.

## Acceptance criteria
- [ ] `GET /analytics/type_breakdown` (operation_id `analyticsTypeBreakdown`) requires `kind`, either `entity` or `event`, and returns nodes with `path`, `parent_path`, `name`, `color` and `mention_count`.
- [ ] `mention_count` counts only annotations mapped directly to that node. Nodes with no mentions are returned only when a descendant has some, so every returned `parent_path` is either null or the path of another returned node.
- [ ] `kind=entity` covers `ALL.Entity` and its descendants. `kind=event` covers annotations with type `event`, under whichever ontology node they are mapped to. Unmapped annotations are left out.
- [ ] With no published snapshot the response is an empty list. An unknown `kind` returns `422`, and a request without a valid token returns `401`.
- [ ] A reusable `Treemap` in `frontend/src/lib/components/charts/` takes nodes with `id`, `parentId`, `label`, `value`, and optional `color` and `href`. The area of each leaf is proportional to its value, and a parent's own value is drawn as a separate leaf so that no mentions are lost.
- [ ] Cells too small for their label hide it and show it in the tooltip. Label text stays at a contrast of at least 4.5:1 against its cell colour in light and dark mode.
- [ ] Cells with an `href` can be reached and opened with the keyboard, and the data is exposed to screen readers as a list or table.
- [ ] The overview shows an entity types panel and an event types panel, each with its own loading, empty and error states.
- [ ] An entity type cell opens `/kb` filtered to that type. Event type cells are not links.

## Out of scope
- Zooming into a branch of the treemap.
- An event browsing page.
- Changing the ontology or its colours.
