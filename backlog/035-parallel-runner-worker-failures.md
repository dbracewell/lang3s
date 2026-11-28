status: approved
approved_by: David Bracewell
approved_hash: 1db104ea3683cf617c6e4bb63bbd9dca64c651fd68f91b234b9aaddb93b115b9

# 035-parallel-runner-worker-failures A failing item or a dead worker never hangs the thread or process runners
Depends on: none

## User story
As a Lang3s developer, I want the thread and process runners to report a failed item and to notice a dead worker so that a single exception or an out-of-memory kill never hangs a pipeline forever or fails silently.

## Acceptance criteria
- [ ] When `map_func` raises for one item in `parallel/thread.py` or `parallel/process.py`, the worker logs the exception with its traceback through the logger, reports that item as failed to the caller, and keeps processing later items.
- [ ] After one item fails, `job_complete` still runs `on_job_complete` once and returns. No worker blocks in the job-complete barrier.
- [ ] The job-complete barrier wait has a timeout, and `shutdown()` aborts the barrier so it returns even while a worker is waiting.
- [ ] In the process runner, `imap` stops and raises an error naming the worker when a worker process exits without sending its `StopEvent` (for example after `SIGKILL`).
- [ ] No `print` remains in `thread.py` or `process.py`.
- [ ] Core tests cover each criterion above, including a test that kills a worker process.

## Out of scope
- Retrying failed items automatically.
- Merging the duplicated thread and process worker loops.
