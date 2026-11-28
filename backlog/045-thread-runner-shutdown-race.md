status: approved
approved_by: David Bracewell
approved_hash: cde021ffbae7b71c74e802677f350701c15e9f737a5cc64596a311b62a9eec30

# 045-thread-runner-shutdown-race Shutting down the thread runner never fails on a worker that has not started
Depends on: none

## User story
As a Lang3s developer using `ThreadingManager`, I want `shutdown()` to work at any moment, even while `imap` is still starting its workers, so that stopping a pipeline never raises and the test gate is not flaky.

## Acceptance criteria
- [ ] `ThreadingManager.shutdown()` called while `submit` is still starting workers returns without raising `RuntimeError: cannot join thread before it is started`.
- [ ] `ThreadingManager.submit` adds a thread to `_threads` only after the thread has started, or `shutdown()` skips threads that have not started.
- [ ] Every worker thread started before `shutdown()` returns is joined or logged as still alive, as today.
- [ ] Core tests cover the race deterministically, for example by pausing `submit` between creating and starting a thread while `shutdown()` runs.

## Out of scope
- The process and async runners.
- Changing the barrier, failure-reporting, or dead-worker behavior from story 035.
