# E10 Corpus Overview entry page

## Goal
The entry page shows what the corpus contains (how big it is, what it is about, who is in it and what happens in it) and gives the user links to start an analysis from.

## Current behaviour (why this epic exists)
- `/` shows only "Hello {name} ({role})".
- The analytics pages answer questions the user already has. Nothing summarizes the corpus for a user who does not know it yet.
- `layerchart` (built on d3) and the shadcn-svelte `ui/chart` wrappers are installed, but no page uses them. There are no reusable chart components.
- No endpoint returns corpus totals.
- `GET /analytics/query` returns ontology leaf names without paths, and `GET /analytics/entity_co_occurrence` returns no KB ids. Its fixed thresholds (more than 10 sentences per term, more than 5 per pair) also return nothing for a small corpus.
- `/documents` has no filters, so a topic has no page to link to.

## Target design
- **Page:** `/` becomes the overview, built in `frontend/src/lib/features/overview/`. Each panel loads, fails and retries on its own.
- **Reusable charts:** generic components live in `frontend/src/lib/components/charts/`. They take typed data and callbacks as props, never fetch data and never import a feature. They compose LayerChart and `ui/chart`; a d3 module is added only when LayerChart cannot do the job.
- **Chart rules:** every chart works in light and dark mode, can be used with the keyboard, has a text alternative, and never relies on colour alone.
- **Data:** aggregates come from the published analytics snapshot through Ibis and `DuckDBRunner`. Each response reads one snapshot generation.
- **Links:** KB entities open `/kb/{kb_id}`, entity types open `/kb` filtered by type, and topics open `/documents` filtered by topic.

## Panels
| Panel | Chart | Story |
| --- | --- | --- |
| Documents, sentences, entities, events | Stat tiles | 171 |
| Top 10 topics | Bar chart | 171 |
| Top 10 KB entities | Bar chart | 171 |
| Coverage (topic and KB) | Stat tiles with a percentage | 171 |
| Entity types and event types | Treemap | 173 |
| How the top KB entities connect | Network graph | 174 |
| Which entities appear in which topics | Heatmap | 175 |
| Start here | Links | 176 |

## Stories (in order)
- 169-corpus-overview-totals-api: corpus totals and coverage counts in one endpoint.
- 170-chart-stat-tile-and-bar-chart: reusable `StatTile`, `BarChart` and the shared chart states.
- 171-corpus-overview-page: the entry page with totals, coverage, top topics and top KB entities.
- 172-documents-topic-and-kb-filters: `/documents` filtered by topic or KB entity, with links from the overview.
- 173-type-breakdown-treemap: reusable `Treemap` with the entity type and event type panels.
- 174-kb-entity-network: reusable `NetworkGraph` with the KB entity network panel.
- 175-topic-entity-heatmap: reusable `Heatmap` with the topic by entity panel.
- 176-overview-start-here: suggested starting points.

Stories 169 to 171 are useful on their own. Stories 172 to 175 do not depend on each other.

## Decisions (2026-12-26)
- LayerChart is used instead of adding d3 directly, because it is already installed and built on d3.
- The entities tile shows distinct KB entities, with total entity mentions as secondary text. Mentions alone mostly reflect corpus size.
- There is no timeline. The only date every document has is its ingest date, which shows when files were loaded and not when things happened.
- Topics are filtered by name, because analytics already groups topics by name.

## Out of scope
- User-configurable or saved dashboards.
- Overviews of part of the corpus (for example one job or one search result).
- LLM-written corpus summaries.
- A timeline based on a document metadata date. It can follow if a corpus has such a key.
