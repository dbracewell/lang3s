status: approved
approved_by: David Bracewell
approved_hash: d043b707560bd8f36295e85dd461a16cdec8fe862eef77fae7276104a3bfad57

# 061-annotation-worker-replace-mode Reannotation jobs replace a document's existing annotations
Depends on: 059-analytics-rebuild-from-postgres

## User story
As a Lang3s modeller, I want a reannotation job to replace the stored annotations of existing documents with the output of the current pipeline, so that the corpus reflects the latest models instead of rejecting the documents as duplicates.

## Acceptance criteria
- [ ] `JobType` has a new value `reannotation`. Annotation jobs (`annotation`) still reject documents whose IDs already exist, as before.
- [ ] For a `reannotation` job, the worker replaces, for each document that exists, everything the pipeline produces (annotations, sentences and their embeddings) in one transaction per document. The document's ID, title, text, metadata and `created_at` are kept, and `updated_at` is set.
- [ ] If replacing one document fails, that document keeps its previous annotations and is counted as failed, and the other documents in the batch are still replaced.
- [ ] A document ID in a reannotation batch that does not exist in Postgres is counted as failed and is not created.
- [ ] A reannotation job sends nothing to the topic model and leaves topic assignments unchanged.
- [ ] A reannotation job writes no files to `_staging/`. When it completes, the worker starts an analytics rebuild (story 059). If a rebuild is already running, the worker starts one more after that rebuild finishes.
- [ ] Unit tests mock Postgres, Redis and the pipeline, and cover replacement, partial failure, unknown IDs, no topic-model calls, and the rebuild trigger.

## Out of scope
- An API or UI to start a reannotation (stories 062 and 063).
- Keeping earlier annotation versions, or undoing a reannotation.
- Refitting topic models.
