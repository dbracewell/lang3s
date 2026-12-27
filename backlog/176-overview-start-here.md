status: approved
approved_by: David Bracewell
approved_hash: 00e7ccc6245b3e240d35cd0a02282d413440b0deed9f39d5b797e27e9aa363e4

# 176 Suggested starting points on the overview
Depends on: 172-documents-topic-and-kb-filters, 173-type-breakdown-treemap, 174-kb-entity-network

## User story
As an analyst who does not know the corpus yet, I want a few suggested starting points so that I can begin my analysis without knowing what to search for.

## Acceptance criteria
- [ ] A "Start here" panel on the overview shows up to four suggestions, each a sentence with the numbers behind it, in this order: largest topic, most mentioned KB entity, most connected pair, most common entity type.
- [ ] The largest topic suggestion names the topic with the most sentences and opens `/documents` filtered by it.
- [ ] The most mentioned entity suggestion names the KB entity with the most mentions and opens `/kb/{kb_id}`.
- [ ] The most connected pair suggestion names the two entities of the network edge with the most shared sentences and opens the profile of the one with more mentions.
- [ ] The most common entity type suggestion names the entity type with the most direct mentions and opens `/kb` filtered to that type.
- [ ] Suggestions use the data the other panels already loaded. Adding the panel causes no extra API requests.
- [ ] A suggestion whose data is empty or failed to load is left out, and the others still appear. If none can be shown, the panel is hidden.
- [ ] Topic and entity names are rendered as text. A name containing markup shows its characters and creates no element.

## Out of scope
- Suggestions written or ranked by an LLM.
- Suggestions based on the user's history or role.
- Dismissing or saving suggestions.
