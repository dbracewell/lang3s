status: approved
approved_by: David Bracewell
approved_hash: 08e5d26f17fecf183168de974ddabe6d52fe92740197687751199c4d524ae2f8

# 154 update TDD workflow for test hygiene and optional tests
Depends on: none

## User story
As a developer, I want the TDD workflow and test-writer guidelines to skip tests when a story needs none and forbid low-value tombstone, prose, or redundant tests so that our test suite stays focused on real behavior.

## Acceptance criteria
- [ ] `PROCESS.md` clarifies that automated tests are required for behavioral and code changes, while non-behavioral stories (such as documentation, workflow/prompt updates, or pure test/code cleanup) may skip the Red phase when confirmed by the human at the Phase 1 checkpoint.
- [ ] `PROCESS.md` defines explicit test hygiene rules forbidding tombstone tests for deleted code/endpoints/files, prose/comment/doc regex tests (`AGENTS.md`, `README.md`, `.env.example`, docstrings), self-tests of test-only helpers, source-text grepping that duplicates linters/typecheckers/`tach`, generated-client codegen tests, and duplicate per-story copies of existing test matrices.
- [ ] `.claude/commands/tdd.md` updates Phase 1 (Intake & Planning) to state explicitly whether automated tests are needed and ask the human to confirm skipping Phase 2 (Red) when they are not, updates Phase 2 to allow being skipped upon that confirmation, and updates Phase 4 (Independent Review) so `agy` checks for unnecessary, tombstone, prose, or redundant tests under `Test Quality & Missing Edge Cases`.
- [ ] `.claude/agents/test-writer.md` includes the concrete test hygiene prohibitions from `PROCESS.md`, instructs extending existing parametrized tests instead of appending duplicate per-story blocks, and instructs reporting that no new tests are needed rather than inventing low-value tests when a story has no new testable behavior.
- [ ] `AGENTS.md` notes under `Rules for every agent` that agents follow the test hygiene rules in `PROCESS.md` and may skip Phase 2 (Red) when no automated tests are needed and the human approves at Phase 1.
- [ ] `pnpm test`, `pnpm run lint`, and `pnpm run typecheck` exit 0.

## Out of scope
- Deleting or trimming existing test files (handled in Story 155).
- Changing any quality gate scripts or configuration (`scripts/`, `.importlinter`, `tach.toml`, `.dependency-cruiser.cjs`, `stryker.config.mjs`).
- Modifying production backend or frontend code.
