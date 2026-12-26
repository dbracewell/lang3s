status: approved
approved_by: David Bracewell
approved_hash: 773f8771ffa4563fd2072593d3ee6432826a199e471252d44961031716d6df98

# 174 KB entity network
Depends on: 171-corpus-overview-page

## User story
As an analyst, I want to see how the most mentioned KB entities are connected so that I can spot groups and relationships worth investigating.

## Acceptance criteria
- [ ] `GET /analytics/kb_network` (operation_id `analyticsKbNetwork`) returns `nodes` (`kb_id`, `name`, `ontology_name`, `color`, `mention_count`) and `edges` (`source`, `target`, `shared_sentence_count`). It takes `limit`, the number of nodes, from 5 to 50 with a default of 30.
- [ ] Nodes are the entities with the most mentions, including those with no edges. Edges join two returned nodes that share at least 2 sentences. Each pair appears once, no node is joined to itself, and only the 100 edges with the most shared sentences are returned.
- [ ] Two mentions of the same pair in one sentence count as one shared sentence. Ties in nodes and edges are broken by id, so the same snapshot always gives the same response.
- [ ] With no published snapshot or no KB files, both lists are empty. A `limit` outside the range returns `422`, and a request without a valid token returns `401`.
- [ ] A reusable `NetworkGraph` in `frontend/src/lib/components/charts/` draws nodes sized by value and edges with widths based on weight. The same data gives the same layout on every load.
- [ ] Hovering or focusing a node highlights it and its neighbours, and shows its name, type and mention count.
- [ ] Nodes with an `href` can be reached with Tab and opened with Enter, and the connections are exposed to screen readers as a list or table.
- [ ] With `prefers-reduced-motion`, the graph appears in its final layout without animation.
- [ ] The overview shows the network panel with its own loading, empty and error states, and each node opens `/kb/{kb_id}`. The empty state is shown when there are no edges.

## Out of scope
- Changing `GET /analytics/entity_co_occurrence` or its thresholds.
- Dragging, zooming or expanding nodes.
- Labelling edges with events or relation types.
