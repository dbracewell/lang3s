status: approved
approved_by: David Bracewell
approved_hash: d4b00039ba416cc2ca5a3bcddb72c388fcd233aec56f025d2554f80887721020

# 005-stream-route-sse-tests Tests cover the GET and OPTIONS handlers of /api/stream
Depends on: none

## User story

As a Lang3s developer, I want unit tests for the `GET` (SSE subscribe) and `OPTIONS` handlers in `frontend/src/routes/api/stream/+server.ts`, so that the route clears the 70% mutation threshold and a regression in auth, capacity limits, per-user filtering, or stream cleanup fails `pnpm test`.

This story only adds tests. The handlers already behave as described below, so the new tests are expected to pass against the current code. If a test shows the code disagrees with a criterion, the implementer fixes `+server.ts` and says so in the handoff note.

## Acceptance criteria

- [ ] New tests live in `frontend/src/routes/api/stream/sse.test.ts` (Vitest, node environment). They mock `$app/env/private`, call the exported handlers directly, and reset listener state between tests with `resetSseListenersForTests()`. `OPTIONS` returns 200 with `Access-Control-Allow-Origin` equal to the mocked `ORIGIN`, `Access-Control-Allow-Methods: GET, POST, OPTIONS`, and `Access-Control-Allow-Headers: *`.
- [ ] `GET` with no signed-in user returns 401 with body `{"message":"Unauthorized"}` and adds no listener (`sseListenerCount()` is unchanged).
- [ ] `GET` returns 503 with body `{"message":"SSE capacity reached"}` and adds no listener when `sseListenerCount()` is already `MAX_SSE_LISTENERS`, and separately when the user already has `MAX_SSE_LISTENERS_PER_USER` listeners while the global count is below its limit.
- [ ] `GET` for a signed-in user returns 200 with headers `Content-Type: text/event-stream`, `Cache-Control: no-cache`, `Connection: keep-alive`, and `X-Accel-Buffering: no`. The first chunk read from the body is exactly `data: {"type":"connection:status","payload":{"status":true}}\n\n`, and with fake timers a `:\n\n` heartbeat chunk arrives after 15 seconds.
- [ ] Security: an event emitted on `sseEmitter` with no `userId`, or with the subscriber's own `userId`, reaches the subscriber as `data: ` followed by `JSON.stringify` of the event and `\n\n`. An event with another user's `userId` is not delivered to that subscriber.
- [ ] Aborting the request's signal, or cancelling the response body, removes the subscriber (`sseListenerCount(userId)` returns to its earlier value) and stops the heartbeat. `pnpm --filter @lang3s/frontend exec stryker run --mutate src/routes/api/stream/+server.ts` then reports a mutation score of at least 70%.

## Out of scope

- The `POST` handler, which story 004-stream-system-key covers in `frontend/src/routes/api/stream/server.test.ts`.
- `event-emitter.ts`, `rate-limiter.ts`, event schemas, and the client-side SSE worker.
- The backend `GET /ontology/stream` route.
- Changes to the mutation threshold, `scripts/mutate.sh`, or `stryker.config.mjs`.
