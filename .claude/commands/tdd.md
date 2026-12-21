---
name: tdd
description: Run an interactive Agentic Agile TDD cycle (Intake -> Red -> Green -> agy Handoff Review -> Refactor & Finalize) for a specific User Story ID (e.g., /tdd 007-env-test-hardening).
---

We are executing an interactive **Agentic Agile TDD** cycle for User Story: **$ARGUMENTS**

Read `AGENTS.md` and `PROCESS.md` first to load project conventions and deterministic quality gate commands (tests, linting, type checking, mutation testing). Follow these 5 phases strictly and **pause for my explicit approval at every `[CHECKPOINT]`**.

**Hard rule:** Never edit `backlog/$ARGUMENTS.md` or tick its acceptance criteria checkboxes. Ticking boxes breaks `approved_hash`; the story is marked `done` only after the pull request merges via `scripts/finish-story.sh $ARGUMENTS`.

### Phase 1: Story Intake & Planning

1. Locate `backlog/$ARGUMENTS.md`. Verify that `status: approved`, that `approved_hash` matches `story_hash` in `scripts/story-lib.sh`, and that `check_structure` passes. If the story is missing, unapproved, or edited after approval, stop and ask me to run `scripts/approve-story.sh $ARGUMENTS`.
2. Extract the **User Story**, **Acceptance Criteria**, and **Out of scope** (and any tasks).
3. Briefly inspect relevant codebase files to understand existing patterns and interfaces.
4. Propose a concrete task breakdown mapped to the Acceptance Criteria, list the target test and source files, and state explicitly whether automated tests are needed (per `PROCESS.md`).
5. **`[CHECKPOINT]`** Wait for me to confirm or adjust the scope and task list before branching or writing any code. If automated tests are not needed (e.g., documentation, workflow/prompt updates, or pure test/code cleanup), ask me to confirm skipping Phase 2 (Red). Once approved, create or switch to branch `story/$ARGUMENTS` from `main`.

### Phase 2: Red (Failing Tests)

*(Skipped when the human confirmed at the Phase 1 `[CHECKPOINT]` that no automated tests are needed.)*

1. Delegate to `test-writer` with the User Story ID, Acceptance Criteria, and target test files.
2. Present the summary of tests added (mapped to Acceptance Criteria) and confirm they failed for the expected reason (missing behavior, not syntax or setup errors).
3. **`[CHECKPOINT]`** Wait for me to review the tests and approve moving to implementation.

### Phase 3: Green (Minimal Implementation + Quality Gates)

1. Delegate to `implementer` with the User Story ID, tasks, and failing test summary.
2. Confirm all deterministic quality gates from `AGENTS.md` (`pnpm test`, `pnpm run lint`, `pnpm run typecheck`, and `pnpm run mutate` when frontend source files changed) exit `0`.

### Phase 4: Independent Review (Handoff to `agy`)

1. Ensure `.tdd/` exists and write `.tdd/review-request.md` containing:
   - **User Story ID & Title**
   - **Acceptance Criteria** (verbatim from `backlog/$ARGUMENTS.md`)
   - **Modified Source & Test Files** (list of file paths)
   - **Review Instructions** telling `agy` to run `git diff main`, inspect the listed files (checking tests against acceptance criteria, test hygiene rules in `PROCESS.md`, correctness, scope, `AGENTS.md` conventions, and security), and write its structured review to `.tdd/review-feedback.md` using these exact sections:
     - `## Acceptance Criteria Check`
     - `## Critical / Must Fix`
     - `## Test Quality & Missing Edge Cases` (explicitly flagging any unnecessary, tombstone, prose, or redundant tests)
     - `## Design & Refactoring Suggestions`
     - `## Verdict` (`APPROVE`, `APPROVE WITH MINOR CHANGES`, or `REQUEST CHANGES`)
2. **`[CHECKPOINT]`** Pause and tell me the handoff is ready (`scripts/review.sh` can be run in another terminal). Wait for me to confirm `.tdd/review-feedback.md` is ready.
3. Once I confirm, read `.tdd/review-feedback.md` and present a concise summary of the findings.
4. **`[CHECKPOINT]`** Recommend fix now, follow-up story, or drop for each feedback item, following "Triaging gaps and review findings" in `PROCESS.md`. Follow-up stories in `backlog/` are only for meaningful items. Ask me to confirm the triage and whether any additional edge-case tests should be added.

### Phase 5: Refactor & Finalize

1. If I requested new edge-case tests, delegate to `test-writer` first (verify Red).
2. If I approved refactorings or fixes, delegate to `implementer` (verify Green).
3. Confirm `backlog/$ARGUMENTS.md` was **not** modified and no acceptance criteria checkboxes were ticked (preserving `approved_hash`).
4. Delete `.tdd/review-request.md` and `.tdd/review-feedback.md` (and remove `.tdd/` if empty).
5. Re-run all deterministic quality gates from `AGENTS.md` (`pnpm test`, `pnpm run lint`, `pnpm run typecheck`, and `pnpm run mutate` when frontend files changed) and verify every gate exits `0`.
6. Propose a concise commit message referencing `$ARGUMENTS` (e.g., `feat(scope): short description [$ARGUMENTS]`), commit on `story/$ARGUMENTS`, and draft or open a pull request against `main` using `.github/pull_request_template.md`. Remind me to run `scripts/finish-story.sh $ARGUMENTS` after merging the PR.
