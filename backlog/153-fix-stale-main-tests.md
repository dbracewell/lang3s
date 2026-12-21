status: approved
approved_by: David Bracewell
approved_hash: 37d4f9fd8065a10ab180b25f2992a49c1b5cf04f2becee3bd1fff82897fa4893

# 153 fix stale tests failing on main
Depends on: none

## User story
As a developer, I want `pnpm test` to pass on `main` so that a failing test gate on a story branch points at that story's change and not at tests that have fallen behind the code.

## Acceptance criteria
- [ ] `backend/packages/services/tests/test_analytics_entity_counts.py::test_queries_entity_counts_computes_metrics_and_orders_descending` calls `queries.entity_counts` with its current signature `(table, ontology, order_by)` and passes for all 4 `order_by` cases, still asserting the expected entity order.
- [ ] `backend/packages/core/tests/test_parallel_worker_failures.py::test_imap_barrier_timeout_defaults_to_300_seconds` asserts a `barrier_timeout` default of `3000.0` for the process manager and `300.0` for the thread manager, and the test name no longer claims a single 300-second default for both. The production default of `3000.0` in `lang3s/core/parallel/process.py` is unchanged, because LLM topic naming needs longer than 300 seconds.
- [ ] The 3 tests in `frontend/src/routes/(main)/analytics/entities/page.svelte.test.ts` that wait for the `Entity List` tab pass. If the cause is a page regression rather than a stale test, the page is fixed so the tab renders with that accessible name, and the PR states which it was.
- [ ] `pnpm test` exits 0 on the story branch.

## Out of scope
- Changing the thread manager's or `BaseSyncManager`'s `barrier_timeout` default.
- Any other change to analytics queries or the entities page beyond what the failing tests need.
