status: approved
approved_by: David Bracewell
approved_hash: 0dd8ce3e563317bf481b064d45aca906a5a83d697f73ffee319c1ebb55751b56

# 175 Topic by entity heatmap
Depends on: 172-documents-topic-and-kb-filters

## User story
As an analyst, I want to see which KB entities appear in which topics so that I can tell what each topic is about and which entities matter to it.

## Acceptance criteria
- [ ] `GET /analytics/topic_entity_matrix` (operation_id `analyticsTopicEntityMatrix`) returns `topics` (names), `entities` (`kb_id`, `name`) and `cells` (`topic`, `kb_id`, `sentence_count`). It takes `topics` and `entities`, the size of each axis, from 5 to 20 with a default of 10.
- [ ] Topics are those with the most sentences and entities are those with the most mentions, in that order. Ties are broken by topic name and by `kb_id`.
- [ ] `sentence_count` counts distinct sentences that are assigned to the topic and mention the entity. Pairs that share no sentence are left out of `cells`.
- [ ] With no published snapshot, no topics or no KB files, all three lists are empty. Sizes outside the range return `422`, and a request without a valid token returns `401`.
- [ ] A reusable `Heatmap` in `frontend/src/lib/components/charts/` takes row labels, column labels and cells, and shades cells on a single-hue scale with a legend showing the lowest and highest values. A missing cell looks different from the lowest value.
- [ ] Hovering or focusing a cell shows its row, column and value. Arrow keys move between cells, and the whole grid is one Tab stop.
- [ ] The data is exposed to screen readers as a table with row and column headers.
- [ ] The overview shows the heatmap panel with its own loading, empty and error states. On a 375px wide screen the grid scrolls inside its panel and the page does not.
- [ ] Activating a cell with a value opens `/documents` filtered by that topic and that entity.

## Out of scope
- Choosing which topics or entities are shown.
- Clustering or reordering rows and columns.
