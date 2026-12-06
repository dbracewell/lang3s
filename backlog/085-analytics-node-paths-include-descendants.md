status: approved
approved_by: David Bracewell
approved_hash: 66dce9de26c1e59f66a94d4000a832f208ff362dccad71b76d0af34e9e2d4d09

# 085-analytics-node-paths-include-descendants A chosen node path also returns every node below it
Depends on: 084-analytics-pages-topic-category

## User story
As a Lang3s analyst, I want entering a node path such as `ALL.Entity` to also give me every node below it, so that I can explore a branch of the ontology without typing each descendant path.

## Acceptance criteria
- [ ] `GET /analytics/counts?category=node&nodes=ALL.Entity` returns an item for `ALL.Entity` and for every ontology node whose path starts with `ALL.Entity.` that has at least one counted unit, and no other nodes. Each count is unchanged from today's count for that node.
- [ ] Descendants are matched on whole labels: `nodes=ALL.Entity.Person` includes `ALL.Entity.Person.Politician` but not `ALL.Entity.PersonGroup`.
- [ ] Overlapping paths, such as `nodes=ALL.Entity&nodes=ALL.Entity.Person`, list each node once, and `total` and paging count each node once.
- [ ] `GET /analytics/cooccurrence` applies the same expansion to `row_nodes` and `col_nodes` independently.
- [ ] A path that names no ontology node still returns 404 with an `ErrorDetail`, and omitting `nodes` still means every node.
- [ ] The counts page and the co-occurrence page show a hint under the node path inputs, "Each path includes the nodes below it.", and their existing tests pass unchanged.

## Out of scope
- Expanding to ancestors, or limiting the expansion to a depth.
- A tree picker for nodes.
