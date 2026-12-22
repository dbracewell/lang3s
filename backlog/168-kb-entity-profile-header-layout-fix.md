status: approved
approved_by: David Bracewell
approved_hash: ac7e30247db2a880deecb9d3e726d6d3fad7b659e2fb467c1c73cfd6060b3bbf

# 168 fix KB Entity Profile header card clipping and alias overflow
Depends on: 164-kb-explorer-ui

## User story
As an analyst viewing a Knowledge Base entity profile (`/kb/[id]`), I want the entity header card to stay fully expanded at its natural height without being clipped by the flex layout, and long alias lists to stay readable without crowding out the page, so that I can always see the entity's canonical name, ontology badge, counts, and aliases.

## Acceptance criteria
- [ ] On `/kb/[id]` (`kb-entity-profile.svelte`), the entity header `Card.Root` uses `shrink-0` (and is not compressed by the scrolling flex container or `Tabs.Root` below it), so the canonical name heading, ontology type badge, mention/document counts, and aliases remain fully visible regardless of how many co-occurring entities or linked documents are rendered below.
- [ ] When an entity has more than a compact threshold of aliases (e.g., > 10), the header shows the first batch of alias badges with a toggle button ("Show all N aliases" / "Show fewer") so entities with dozens of aliases do not dominate the viewport while still keeping all aliases accessible.
- [ ] Component tests in `kb-entity-profile.svelte.test.ts` verify that the header card has non-shrinking layout (`shrink-0`) and that long alias lists collapse by default and expand/collapse when the toggle button is clicked.

## Out of scope
- Changing KB backend profile endpoints or alias generation logic.
- Redesigning the Overview/Events tabs layout beyond preventing header clipping.
