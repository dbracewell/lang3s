# E5 Analytics by category

## Goal
Analysts pick what to count (a category) and what to count it in (a unit), and browse results page by page. This replaces the column-based `group_by` of `GET /analytics/annotations/counts` and the single-axis `by` of `GET /analytics/annotations/cooccurrence`.

## Categories and units
| Category | Item | `key` | Allowed units |
| --- | --- | --- | --- |
| `node` | ontology node path; counts include descendants, so a mention also counts toward every ancestor | not allowed; optional `nodes` list, omitted means every node | mention, sentence, document |
| `annotation_metadata` | value of the annotation's `metadata_json[key]` | required | mention, sentence, document |
| `sentence_metadata` | value of the sentence's `metadata_json[key]` | required | sentence, document |
| `topic` | the sentence's topic | not allowed | sentence, document |
| `document_metadata` | value of the document's `metadata_json[key]` | required | document |

The ontology root is named `ALL`, so "every node" is expressed by omitting `nodes`, not by the value `ALL`.

## Target design
```
services/domain/analytics/
  schemas.py   CategorySpec (category, key, nodes) and the category-unit table
  queries.py   unit_table(spec, unit) -> (item, label, unit_id); counts and cooccurrence build on it
  sources.py   annotations, documents, sentences, sentence_topics
```
Every category produces the same unit table, so co-occurrence works for any pair of categories with no per-pair code.

## Stories
- 074-analytics-counts-by-category: `GET /analytics/counts`, paginated, `node` category.
- 075-analytics-cooccurrence-two-axis: `GET /analytics/cooccurrence`, paginated along rows and columns.
- 076-analytics-snapshot-documents-sentences: document and sentence rows in the snapshot.
- 077-analytics-metadata-categories: the three metadata categories.
- 082-topics-persisted: the `topics` table, read and written by the topic worker at finalization.
- 083-sentence-topic-assignments: the `sentence_topics` table, recomputed by cosine similarity after topics are saved.
- 078-analytics-topic-category: the `topic` category, from a corpus-wide topics file replaced after each finalization.
- 079-analytics-counts-page-categories: the counts page uses the new endpoint.
- 080-analytics-cooccurrence-page-two-axis: the heatmap uses the new endpoint.
- 081-analytics-remove-annotation-endpoints: remove the two `/analytics/annotations/*` endpoints.

## Out of scope
- Filters (for example `type`, or restricting one category by another). A later epic adds them once all categories exist.
- Rolling nodes up to a depth (`node_depth`). Ancestor counts cover the main use.
- Association measures such as PMI.
