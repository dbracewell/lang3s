status: approved
approved_by: David Bracewell
approved_hash: b2a401d505667fe818500cf40d956f86fb9e746c0acd36bf21a4810d6cefadbf

# 068-analytics-cooccurrence-api Users can fetch how often annotations co-occur in the same sentence
Depends on: 056-analytics-shared-annotation-filters

## User story
As a Lang3s analyst, I want counts of how often pairs of annotation values appear in the same sentence, so that I can chart which people, organizations and other entities are mentioned together.

## Acceptance criteria
- [ ] `GET /analytics/annotations/cooccurrence` (operation id `analyticsAnnotationCooccurrence`) accepts:
  - `by`: one of `type`, `mapping` or `value`;
  - `top`: 1 to 200, default 50;
  - `min_count`: at least 1, default 1;
  - every `AnnotationFilter` field.
  Invalid values return 422 with an `ErrorDetail`.
- [ ] It returns `{"rows": [...]}`, where each row is `{"item_a": ..., "item_b": ..., "count": ...}`. `item_a` sorts before `item_b`, and `count` is the number of sentences, identified by `document_id` and `sentence_id`, that contain both.
- [ ] An item that appears several times in one sentence counts once for that sentence. A pair is never reported with the same item twice or in both orders.
- [ ] Only the `top` most frequent items are paired, where frequency is the number of sentences an item appears in. Rows with `count` below `min_count` are left out.
- [ ] Rows are sorted by `count` descending, then by `item_a` and `item_b` ascending.
- [ ] Annotations whose `by` column is `null` are ignored. When no Parquet files exist, or no pair qualifies, the response is `{"rows": []}`.
- [ ] The query is a pure Ibis builder in `queries.py` and runs through the shared runner, so the story 053 limits apply. A request without a valid JWT returns 401.
- [ ] Tests use small fixtures and cover the pair counts, duplicates within one sentence, `top`, `min_count`, the filters, the sort order, null items, the empty case, 422 and 401.

## Out of scope
- Co-occurrence across a whole document or within a token window.
- Association measures such as PMI or lift.
- Grouping by ontology node.
- The frontend (story 069).
