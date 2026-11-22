# 005-stream-route-sse-tests: handoff

Story: [backlog/005-stream-route-sse-tests.md](../backlog/005-stream-route-sse-tests.md)

## Summary

This story only adds tests. [frontend/src/routes/api/stream/sse.test.ts](../frontend/src/routes/api/stream/sse.test.ts) has 26 Vitest tests for the `OPTIONS` and SSE `GET` handlers in [frontend/src/routes/api/stream/+server.ts](../frontend/src/routes/api/stream/+server.ts). The test-writer wrote them in commit ff48d3d. No source file changed, and there was no implementer round.

**This branch was finished by hand, not by `scripts/run-story.sh`.** The tests pass against the existing handlers, which is what the story intends. The driver's red-phase check (`scripts/run-story.sh:160-162`) stops any run whose tests pass before implementation, so the driver stopped after the test-writer. On David Bracewell's instruction, Claude Code ran the remaining driver steps by hand: it committed the tests, ran the gates, ran Stryker on `+server.ts`, ran both reviewers with the driver's `agy` invocation, and opened the PR. The red check was the only step skipped. Supporting test-only stories in the driver is left as a possible follow-up gate change.

## Acceptance criteria

1. **Met.** The tests are in `sse.test.ts`, mock `$app/env/private`, and call the handlers directly. Listener state is reset with `resetSseListenersForTests()`. `OPTIONS` returns 200 with the three CORS headers. Shown by the `OPTIONS /api/stream (criterion 1)` block.
2. **Met.** `GET` with no user returns 401 `{"message":"Unauthorized"}` and adds no listener. Shown by the `GET /api/stream unauthenticated (criterion 2)` block.
3. **Met.** `GET` returns 503 at the global limit and at the per-user limit, and adds no listener either way. Boundary cases one below each limit are accepted, and another user's full quota doesn't block this user. Shown by the `capacity limits (criterion 3)` block.
4. **Met.** The SSE headers, the exact first `connection:status` chunk, and the 15-second heartbeat (using fake timers, and checked not to arrive early) are covered. Shown by the `successful subscribe (criterion 4)` block.
5. **Met (security).** Events with no `userId`, or with the subscriber's own, are delivered as `data: <JSON>\n\n`. Another user's events are not delivered, and that user's subscriber gets them while this one doesn't. Shown by the `per-user event filtering (criterion 5, security)` block.
6. **Met.** Aborting or cancelling removes the subscriber and stops the heartbeat. Abort followed by cancel removes it only once, and cleaning up one stream leaves the user's other stream subscribed. The mutation score is in Gate results. Shown by the `cleanup (criterion 6)` block.

## Gate results

- `pnpm test` passes: 265 backend tests, and 6 frontend Vitest files with 74 tests. There are no Playwright e2e tests.
- `pnpm run lint && pnpm audit --audit-level high && pnpm --dir frontend audit --audit-level high` passes.
- **Mutation:** `scripts/mutate.sh` skips mutation testing because no source file changed. Running `pnpm --filter @lang3s/frontend exec stryker run --mutate src/routes/api/stream/+server.ts` by hand gives **75.57%** against a 70% break threshold. Of 131 mutants, 99 were killed, 16 survived, and 16 had no test coverage (99 / 131 = 75.57%; the covered-only score is 86.09%). About half of the survivors are in `POST`, which is out of scope. The rest are redundant cleanup guards in `GET`, such as the `closed` re-entry check, which give the same result in a single-threaded test.

## Notes for reviewers

- The story validator's minor note about leftover heartbeat timers is handled in the test file: `afterEach` cancels every stream a test opened and restores real timers.
- `POST` is tested separately in `server.test.ts`, from story 004.
