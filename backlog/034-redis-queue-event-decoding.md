status: approved
approved_by: David Bracewell
approved_hash: cf791b018a49e841cee230cf2532a7226e2006701c980a0b7ff8068547df9b20

# 034-redis-queue-event-decoding Events read from a Redis queue keep their type
Depends on: none

## User story
As a Lang3s developer using a Redis-backed queue, I want every event to come back from Redis as the same type it was sent as so that finishing a job runs its job-complete handler instead of shutting down every worker.

## Acceptance criteria
- [ ] A `JobCompleteEvent` put on a `RedisQueueSource` is read back as a `JobCompleteEvent` with the same job ID, so `on_job_complete` runs and the workers keep running.
- [ ] A `StopEvent` is read back as a `StopEvent`.
- [ ] A plain `Event` whose payload is a dict (for example `{"foo": 1}`), with or without a `payload_model`, is read back as an `Event` with that payload, never as a `StopEvent`.
- [ ] A raw dict pushed by another producer without the event envelope is read back as an `Event` with that dict as its payload.
- [ ] `RedisClient.dequeue` and `RedisAsyncClient.dequeue` with `timeout=0` return `None` at once when the queue is empty instead of blocking forever. The docstrings say so.
- [ ] Core tests cover each criterion above, using a round trip through the real serializer.

## Out of scope
- Changing the event models' fields.
- Other queue backends.
