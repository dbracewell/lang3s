status: approved
approved_by: David Bracewell
approved_hash: 2b0ded97cd534fcbce3ce0b41ef7e5c7c284f11536298856b94d4eeb8a8adf5e

# 102-topic-worker-reset-on-delete-all Reset the topic worker's topics when all documents are deleted
Depends on: 100-delete-all-documents-endpoint

## User story
As a Lang3s admin, I want deleting all documents to also reset the topic model, so that topics from deleted documents never come back after the corpus is reset.

## Acceptance criteria
- [ ] After `DELETE /documents` succeeds, the topic reducer file (`topic_reducer.npz` under `models_dir`) no longer exists.
- [ ] After `DELETE /documents` succeeds, the running topic worker drops its in-memory topics and reducer, without a restart, before it processes its next task.
- [ ] After a reset, the next annotation job's topic finalize writes only topics learned from documents added after the reset, and no topic from before the reset is written to `topics`.
- [ ] If the worker cannot be told to reset, `DELETE /documents` still returns 200 and the failure is logged.

## Out of scope
- Changing how topics are learned, clustered or assigned to sentences.
- Resetting any model other than the topic model.
- Any user interface.
