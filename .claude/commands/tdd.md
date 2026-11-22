---
name: tdd
description: Run an interactive Agentic Agile TDD cycle (Intake -> Red -> Green -> Neon Review -> Refactor & Close) for a specific User Story ID (e.g., /tdd US-104).
---

We are executing an interactive **Agentic Agile TDD** cycle for User Story: **$ARGUMENTS**

Read `AGENTS.md` first to load project conventions and deterministic quality gate commands (linter, type-checker, test runner). Follow these 5 phases strictly and **pause for my explicit approval at every [CHECKPOINT]**.

### Phase 1: Story Intake & Planning

1. Locate `$ARGUMENTS` in backlog/.
2. Extract the parent **Epic**, **User Story**, **Acceptance Criteria**, and **Tasks**.
3. Briefly inspect relevant codebase files to understand existing patterns and interfaces.
4. If tasks are missing or too coarse, propose a concrete task breakdown mapped to the Acceptance Criteria and list the target test and source files.
5. **[CHECKPOINT]** Wait for me to confirm or adjust the scope and task list. Once approved, mark `$ARGUMENTS` as `In Progress` in `todo.md`.

### Phase 2: Red (Failing Tests)

1. Delegate to `test-writer` with the User Story ID, Acceptance Criteria, and target files.
2. Present the summary of tests added (mapped to Acceptance Criteria) and confirm they failed for the expected reason.
3. **[CHECKPOINT]** Wait for me to review the tests and approve moving to implementation.

### Phase 3: Green (Minimal Implementation + Quality Gates)

1. Delegate to `implementer` with the User Story ID, tasks, and failing test summary.
2. Confirm all deterministic quality gates from `AGENTS.md` (tests, linting, type checking) exit `0`.
3. Check off completed tasks in `todo.md`.

### Phase 4: Independent Review (Handoff to `agy`)

1. Ensure `.tdd/` exists and write `.tdd/review-request.md` containing:
   - **User Story ID & Title**
   - **Acceptance Criteria** (verbatim from `todo.md`)
   - **Modified Source & Test Files** (list of file paths)
   - **Review Instructions** telling `agy` to run `git diff`, inspect the listed files, and write its structured review to `.tdd/review-feedback.md` using these exact sections:
      - `## Acceptance Criteria Check`
      - `## Critical / Must Fix`
      - `## Test Quality & Missing Edge Cases`
      - `## Design & Refactoring Suggestions`
      - `## Verdict` (`APPROVE`, `APPROVE WITH MINOR CHANGES`, or `REQUEST CHANGES`)
2. **[CHECKPOINT]** Pause and tell me the handoff is ready. Wait for me to run the review in `agy` and confirm `.tdd/review-feedback.md` is ready.
3. Once I confirm, read `.tdd/review-feedback.md` and present a concise summary of the findings.
4. **[CHECKPOINT]** Ask me which feedback items to apply now, which to defer (as new follow-up tasks in `todo.md`), and whether any additional edge-case tests should be added.

### Phase 5: Refactor & Story Closure

1. If I requested new edge-case tests, delegate to `tdd-tester` first (verify Red).
2. Delegate approved refactorings and fixes to `tdd-implementer` (verify Green and all `AGENTS.md` quality gates).
3. Check off all completed Acceptance Criteria and Tasks in `todo.md` and mark `$ARGUMENTS` as `Done`.
4. Delete `.tdd/review-request.md` and `.tdd/review-feedback.md`.
5. Propose a concise conventional commit message referencing `$ARGUMENTS` (e.g., `feat(scope): short description [US-104]`).
