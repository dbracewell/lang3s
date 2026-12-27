status: approved
approved_by: David Bracewell
approved_hash: e54d5e815f6470227b380b410d95dc1e5e2eab2e0aad6300d0ddcf6672866613

# 194-tests-without-redis Backend tests never use a real Redis
Depends on: none

## User story
As a developer, I want the backend tests to run without a real Redis so that they give the same result in CI as on my machine and never write to my Redis.

## Context
Since story 161, the annotation worker stores each batch's document IDs in Redis through `record_job_document_ids`. The worker tests written before that do not replace the call. With Redis running they pass and write test IDs to it, in keys that last 7 days. Without Redis, each call retries before giving up, and `test_ac4_post_commit_publish_failure_is_logged_distinctly_from_update_failure` fails on the extra error message. CI has no Redis, so its Test job fails there and stops before the frontend tests.

On 2026-12-27, 21 tests in `backend/packages/services` and `backend/packages/core` tried to reach Redis: 10 in `test_annotation_batch_isolation.py`, 8 in `test_annotation_reannotation.py` and 3 in `test_job.py`. Only test files need to change.

## Acceptance criteria
- [ ] With no Redis reachable, `pnpm test` exits 0 on a developer machine.
- [ ] With a Redis running, the backend tests open no connection to it and leave its keys unchanged.
- [ ] A test in `backend/packages/services` that tries to reach a real Redis fails at once with a message saying to use a fake, even when the code under test catches connection errors.
- [ ] Every existing test case and assertion in the three files is kept.
- [ ] With no Redis reachable, `test_annotation_batch_isolation.py` finishes in under 30 seconds (over 6 minutes on 2026-12-27).
- [ ] The CI Test job passes on the pull request, including the frontend tests.

## Out of scope
- Changing production code, including Redis retries.
- Adding a Redis service to CI.
- Changing CI workflows or gates.
