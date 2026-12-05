status: approved
approved_by: David Bracewell
approved_hash: 27202771025d803834f7ecd2cc96ed143f9bda7aa815e7dd2dce03fc8c27deeb

# 076-analytics-snapshot-documents-sentences Analytics snapshots include document and sentence metadata
Depends on: 058-analytics-snapshot-generations

## User story
As a Lang3s analyst, I want document and sentence metadata in the analytics snapshot, so that analytics can count by metadata without querying Postgres for every request.

## Acceptance criteria
- [ ] `snapshots.py` defines `DOCUMENT_SCHEMA` (`document_id`, `metadata_json`) and `SENTENCE_SCHEMA` (`document_id`, `sentence_id`, `metadata_json`), all strings, with `metadata_json` as JSON text as in `ANNOTATION_SCHEMA`.
- [ ] Each annotation batch also writes one document row per document and one sentence row per sentence to the job's staging area. Sentences are the document's sentence annotations, and `sentence_id` matches the `sentence_id` of the annotations in that sentence.
- [ ] Publishing a job makes its annotation, document and sentence rows visible in the current generation together: a reader that sees the job's annotations also sees its documents and sentences. A job with no staged files still publishes nothing.
- [ ] A rebuild writes the document rows from `documents.metadata` and the sentence rows from the `text_annotations` rows whose `type` is `sentence`, into the new generation, in the same batches and under the same lock as the annotation rows.
- [ ] `sources.py` gains `documents(con, root)` and `sentences(con, root)`, which read the current generation as `sources.annotations` does and return `None` when there are no files. Generations published before this story, with no document or sentence files, read as `None` until the next rebuild, and existing annotation reads are unchanged.
- [ ] Tests cover the schemas, a batch and a publish, the rebuild with mocked Postgres rows, a document with no sentences, a generation from before this story, and that existing annotation counts and co-occurrence responses are unchanged.

## Out of scope
- Counting by metadata (story 077) and topics (story 078).
- Snapshot rows for metadata keys that are not registered in `global_metadata`; every key is kept.
