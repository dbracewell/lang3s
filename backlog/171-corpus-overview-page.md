status: approved
approved_by: David Bracewell
approved_hash: 23125f577b631d511e81cfa60aa2384581d1cf7dde24d5033f6cbeb129ebce99

# 171 Corpus overview entry page
Depends on: 169-corpus-overview-totals-api, 170-chart-stat-tile-and-bar-chart

## User story
As an analyst, I want the entry page to show the size of the corpus, its main topics and its most mentioned KB entities so that I understand what it contains before I start my analysis.

## Acceptance criteria
- [ ] `/` shows the overview from a new feature module `frontend/src/lib/features/overview/` and no longer shows the "Hello" heading.
- [ ] Four tiles show documents, sentences, entities and events. The entities tile shows `kb_entity_count` with `entity_mention_count` as secondary text. The documents tile links to `/documents` and the entities tile links to `/kb`.
- [ ] A top topics panel shows up to 10 topics ordered by sentence count, highest first, using the existing `GET /analytics/query`.
- [ ] A top KB entities panel shows up to 10 entities ordered by mention count, highest first, using the existing `GET /kb/entities`. Bars use the entity's ontology colour with the type name as the group, and each bar opens `/kb/{kb_id}`.
- [ ] A coverage panel shows the percentage of sentences with a topic and the percentage of KB-eligible mentions linked to the KB, each with its two counts (for example "820 of 1,000 sentences"). A denominator of `0` shows "Not available" instead of a percentage.
- [ ] When `document_count` is `0`, the page shows an empty state instead of the panels. Users with the `job:create` permission also see a link to `/system/jobs` to add documents; other users do not.
- [ ] When documents exist but there are no topics or no KB entities, only that panel shows its empty message.
- [ ] If one request fails, only the panels using it show an error with Retry, and Retry repeats only that request. No raw backend error text is shown.
- [ ] Topic names, KB entity names and type names are passed through `sanitizeText` (`features/common/sanitizers.ts`) before they reach a chart, so control and text-direction characters never appear in a label, tooltip or legend.
- [ ] The panels stack in one column on a 375px wide screen with no horizontal page scrolling.

## Out of scope
- Links from topics (story 172).
- Treemap, network, heatmap and suggestion panels (stories 173 to 176).
- Live updates while an annotation job is running.
