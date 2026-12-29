status: approved
approved_by: David Bracewell
approved_hash: 05e0f5a4f0a2ada8960aefa9e946613dd4520a63187b79dc59b4d434abb7eb35

# 195-requeue-on-worker-stop Keep unfinished documents when the annotation worker stops
Depends on: 183-backend-image

## User story
As an operator, I want to stop or upgrade Lang3s during an annotation job so that the job finishes after the restart without losing documents.

## Context
The worker takes documents off the Redis queue before it annotates them. Stopping it mid-batch loses them, and the job stays "Running" with nothing left to process. Seen while testing 183-backend-image. 187-compose-stack requires queued jobs to survive a restart. Docker kills a container that has not stopped in time, so putting documents back only on `SIGTERM` is not enough.

## Acceptance criteria
- [ ] After `SIGTERM` during a batch, the worker exits within 30 seconds. After a restart, every document of the job is annotated and the job is marked completed.
- [ ] The same holds when the worker is killed with `SIGKILL` during a batch.
- [ ] A document that was saved before the stop is not stored twice and is not counted as failed.
- [ ] A job whose completion marker was taken off the queue before the stop is still marked completed after the restart.
- [ ] Reannotation jobs resume in the same way.
- [ ] On `SIGTERM`, the worker stops its child processes and leaves none running.
- [ ] With more than one worker process, a restart does not annotate a batch twice at the same time.

## Out of scope
- Resuming a partly annotated batch from the middle.
- Keeping topic calculations that were still running in the API.
