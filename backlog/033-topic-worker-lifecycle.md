status: approved
approved_by: David Bracewell
approved_hash: 9902b87e4e932347718cab44ec4e02378bbf2f2cc2863c89338aa778cc33d8d3

# 033-topic-worker-lifecycle The topic worker survives errors, logs them, and stops cleanly
Depends on: none

## User story
As a Lang3s operator, I want the topic model worker in the API process to keep running after an error, log what went wrong, stop when the app shuts down, and never leave topics half-merged, so that topic results stay complete and correct.

## Acceptance criteria
- [ ] The `lifespan` in `apps/main.py` keeps a reference to the topic worker task, cancels it on shutdown, and waits for it to finish before closing the database session manager.
- [ ] If `read_topics` fails at startup, the worker logs the error with the logger (not `print`) and retries with a delay instead of exiting.
- [ ] Errors in the worker loop are logged with `logger.exception`. No `print` remains in `domain/topic/worker.py`.
- [ ] If `_merge_topics` in `nlp/pipeline/topic/model.py` raises partway through, the topic set, `_to_remove` and the index are the same as before the merge started, and the error reaches the caller.
- [ ] `_next_doc_id` is updated from document IDs, not topic IDs, when topics are read.
- [ ] Services and nlp tests cover each criterion above with Redis, the database and the model mocked.

## Out of scope
- Running the topic model in more than one API worker process. Known limitation: run the API with one worker while the topic worker lives in-process.
- Moving the topic worker to its own process.
