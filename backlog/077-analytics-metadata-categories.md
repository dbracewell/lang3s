status: approved
approved_by: David Bracewell
approved_hash: f7724b71d5e3a43f7725e54a37a9f89158909210b68f3a4195eff972e587bad9

# 077-analytics-metadata-categories Users can count and pair document, sentence and annotation metadata values
Depends on: 075-analytics-cooccurrence-two-axis, 076-analytics-snapshot-documents-sentences

## User story
As a Lang3s analyst, I want to count and cross-tabulate metadata values, such as a document's source or an annotation's sentiment, so that I can compare how entities and themes vary across them.

## Acceptance criteria
- [ ] `category` (and `row_category` and `col_category`) accepts `annotation_metadata`, `sentence_metadata` and `document_metadata` in `GET /analytics/counts` and `GET /analytics/cooccurrence`. Each requires `key`, a string of 1 to 255 characters. A missing `key`, or a unit not allowed by the story 074 table (for example `sentence_metadata` with `mention`), returns 422 with an `ErrorDetail`.
- [ ] `key` must name a `global_metadata` entry whose `source` matches the category (`annotation`, `sentence` or `document`). Otherwise the response is 404 with an `ErrorDetail`. The entry is read through the request's `AsyncSession` before the DuckDB query.
- [ ] An item is the value of `metadata_json[key]`: a string as is, a number or boolean as its JSON text (`3`, `2.5`, `true`), and an array as one item per element. Null, missing and object values are skipped. `label` equals `item`. A unit counts once per item, even when an array repeats a value.
- [ ] `annotation_metadata` reads the annotation rows (a mention is an annotation), `sentence_metadata` reads the story 076 sentence rows, and `document_metadata` reads the story 076 document rows. The sentence and document units of every category use the same keys, so any two categories pair in co-occurrence. For example, ontology nodes against `document_metadata` `source` with `unit=document` counts the documents that have an annotation in the node's subtree and that `source` value.
- [ ] When the snapshot has no document or sentence rows, the matching category returns no items, with `total` 0.
- [ ] Tests use Parquet fixtures and a mocked metadata repository, and cover each category with each allowed unit, string, number, boolean, array, null, missing and object values, a repeated array value, a node against metadata pairing, a metadata against metadata pairing, the 422 cases, the 404 case and the empty case.

## Out of scope
- Bucketing numbers or dates into ranges, and applying `formatter`.
- Topics (story 078) and frontend changes (stories 079 and 080).
