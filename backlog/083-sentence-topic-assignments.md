status: approved
approved_by: David Bracewell
approved_hash: 330bde8d9f292ba6bc2fa8382797eb5e342b1a78f2298de4ab4325ccd8195e71

# 083-sentence-topic-assignments Sentences are assigned to topics by embedding similarity after topics are saved
Depends on: 082-topics-persisted

## User story
As a Lang3s analyst, I want every sentence linked to the topics it is similar to, recomputed whenever topics change, so that I can count and filter sentences and documents by topic.

## Acceptance criteria
- [ ] A new Alembic migration creates the table `sentence_topics` with `document_id`, `sentence_id`, `topic_id` and `similarity` (float). Its primary key is (`sentence_id`, `topic_id`), it has an index on `topic_id`, and its foreign keys to `topics`, `documents` and the sentence's `text_annotations` row cascade on delete. The downgrade drops the table.
- [ ] A sentence is assigned to every topic whose cosine similarity with the sentence embedding is at least `config.topic_model_similarity_threshold`. Only `text_annotations` rows with `type` equal to `sentence` that `embedding_search` would consider are assigned. A sentence can have no topic or several.
- [ ] After `write_topics` succeeds during `FINALIZE`, and before the finished message is published, the assignments are recomputed: all rows are deleted and inserted again from one `INSERT ... SELECT` built with the SQLAlchemy expression API, in one transaction. Readers see either the old or the new assignments, never a mix.
- [ ] In the same transaction, each topic's `sentence_count` and `document_count` are set to its number of assigned sentences and distinct documents. This replaces the counts limited to 1000 that `write_topics` stores.
- [ ] If recomputing fails, the transaction is rolled back, so the previous assignments and counts stay. The error is logged, and the finished message is still published.
- [ ] Tests mock the session, as `test_repository.py` does, and compile the statements with the PostgreSQL dialect. They check that the insert compares cosine similarity with `>=` against the configured threshold, keeps only sentence rows, and runs in the same transaction as the delete and the count update. They also cover the finalize order, a failed recompute that rolls back and still publishes, and the migration (as in `test_alembic.py`).

## Out of scope
- A materialized view. A materialized view's definition fixes the threshold when it is created, but a table rebuilt in one transaction uses the current config value and still never shows readers a partial result.
- Assigning only the new sentences of a job, since topics change for the whole corpus at every finalization.
- Analytics over topics (story 078).
