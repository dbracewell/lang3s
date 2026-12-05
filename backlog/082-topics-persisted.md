status: approved
approved_by: David Bracewell
approved_hash: 12940318811cec1a0525ee022a91dcbdd2626c84316486d95cce3f1170fa3519

# 082-topics-persisted Topics are saved to Postgres when the topic model finalizes
Depends on: 033-topic-worker-lifecycle

## User story
As a Lang3s analyst, I want the topics found during annotation saved to the database, so that they survive restarts and can be used for analytics.

## Acceptance criteria
- [ ] `services/domain/topic/models.py` defines `TopicModel` (table `topics`) with `id` (autoincrement integer primary key), `name` (text), `is_fixed` (boolean), `embedding` (`HALFVEC(config.semantic_embedding_dimension)`), `sentence_count` and `document_count` (integers), and `created_at` and `updated_at` (timezone-aware, set by the server), all not null, plus the HNSW index `idx_topics_embedding_hnsw` with `halfvec_cosine_ops`. A new Alembic migration creates the table and index, and its downgrade drops them.
- [ ] `TopicRepository.read_topics` returns one topic per row with its stored id, name, flags, embedding and counts. The topic model fills in the fields that are not stored: the reduced centroid from its reducer, `min_sim_threshold` from `config.topic_model_similarity_threshold`, and empty `doc_ids` and `keyword_counts`. Loaded topics have `is_existing` set to true.
- [ ] `TopicRepository.write_topics(to_update, to_remove)` implements `TopicWriter` in one transaction with the SQLAlchemy expression API. It inserts topics whose `is_existing` is false (the database assigns their ids), updates the others by id, and deletes `to_remove` by id. It returns the written topics carrying their database ids and with `is_existing` set to true.
- [ ] When the topic worker handles `FINALIZE`, it flushes the model, then calls `Lang3sTopicModel.write_topics` with the repository's writer and the search repository, and then publishes the finished message. If writing fails, the error is logged, the model keeps its topics, and the finished message is still published.
- [ ] After a restart, the worker loads the stored topics through `read_topics`, so new sentences are matched against them and their ids are kept.
- [ ] Tests mock the database session and the topic model, and cover reading rows into topics, inserting new topics, updating and deleting existing ones, ids returned from the database, the finalize order, a failed write, and loading on startup. A migration test, as in `test_alembic.py`, checks that the upgrade creates the table and index and the downgrade drops them.

## Out of scope
- Which sentences belong to which topic (story 083).
- Topic API endpoints or frontend pages, and changes to how the topic model clusters or names topics.
