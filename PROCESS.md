# Delivery process

## Work items

- All work starts from an approved user story in `backlog/`. Each story has a user-facing goal and testable acceptance criteria.
- A story is done only when every crucial behavioral acceptance criterion has a passing test (skip new tests when a change is trivial, visual-only, or non-behavioral and the human confirms at the Phase 1 checkpoint), all `AGENTS.md` quality gates pass, and a human has approved the pull request.
- After the story's pull request is merged, mark it done with `scripts/finish-story.sh <id>`. It sets `status: done` and opens a pull request with that change. Don't tick the criteria boxes: they are part of the approved text, so ticking them breaks the approval hash.
- Scope is fixed by the story. Work outside it goes into a new story, unless it naturally fits within the current story.

## Triaging gaps and review findings

Sort every gap or review finding that comes up during a story into one of three outcomes:

1. **Fix now:** it matters for this story's goal or acceptance criteria. Do it in this story.
2. **Follow-up story:** it matters, but it is outside this story's goal (for example a real security, correctness or user-facing issue elsewhere). Draft a new story in `backlog/`.
3. **Drop:** it is a nice-to-have, a style preference, or already acceptable. Don't do it. If a reviewer should know about it, note it under "Open questions and risks" or "Out of scope" in the pull request.

Follow-up stories are allowed but must be meaningful. Don't let every story spawn a follow-up. When in doubt, choose fix now or drop.

## Story approval

- A story must be approved by a human before any agent works on it. Approve with `scripts/approve-story.sh <id>` after reading the story. It records the approval on a `chore/story-<id>-approved` branch (built in a temporary worktree, so other drafts and uncommitted changes in your checkout are left alone) and opens a pull request. Merge it before running the story, because work branches from `main`.
- Approval covers the exact story text. Any later edit requires re-approval.
- Stories are rejected if they have placeholders, more than the configured number of criteria, more than the configured word limit, or criteria that a validator finds vague or untestable.
- Stories are sized to one user-facing behavior. If a story can't be done within the diff limit, split it into smaller stories and approve each one.
- Agents may draft stories but never approve them, and never change a story after approval.

## Interactive TDD workflow

Stories are implemented interactively in Claude Code using `/tdd <story-id>`, coordinated across isolated sub-agents and an independent reviewer:

1. **Intake & Plan (Orchestrator):** Read the approved story from `backlog/` and load deterministic quality gates from `AGENTS.md`. Propose a task breakdown and target files, and state explicitly which automated tests (if any) are crucial. Only write tests for crucial behavior (see "Test hygiene"); skip the Red phase when no crucial automated tests are needed and the human confirms at the Phase 1 checkpoint. Pause for human approval before branching or writing code.
2. **Red (`test-writer` sub-agent, Claude Opus):** Write failing unit and integration tests mapped directly to the story's acceptance criteria before any implementation exists (skipped when the human confirms at the Phase 1 checkpoint that no automated tests are needed). Confirm new tests fail for the right reason (missing behavior, not syntax or setup errors). Pause for human review of the tests.
3. **Green (`implementer` sub-agent, Claude Opus):** Write the minimal production code required to make the tests pass and run all deterministic quality gates in `AGENTS.md` (tests, linting, type checking, mutation testing). Never edit, weaken, or delete tests to make them pass; if a test contradicts the story, stop and report the discrepancy to the human.
4. **Independent Review (`agy` / Gemini Neon):** Claude Code writes `.tdd/review-request.md` with the story ID, acceptance criteria, and modified file paths, then pauses. The human runs `scripts/review.sh` (or `agy`) in a separate terminal to inspect `git diff` and write a structured review to `.tdd/review-feedback.md` (covering Acceptance Criteria Check, Critical/Must Fix, Test Quality, Refactoring Suggestions, and Verdict).
5. **Refactor & Finalize:** Claude Code reads `.tdd/review-feedback.md` and presents the findings. Claude Code recommends fix now, follow-up story, or drop for each item (see "Triaging gaps and review findings"). The human decides which items to apply now, which meaningful ones become follow-up stories, which to drop, and whether to add edge-case tests (via `test-writer` Red -> `implementer` Green). Re-run all `AGENTS.md` quality gates until they exit `0`, and delete `.tdd/review-request.md` and `.tdd/review-feedback.md` before opening the PR.

- Keep test coverage on new behavior, including failure cases and security-relevant paths.
- Keep `.tdd/` in `.gitignore` so ephemeral review handoff files are never committed.

## Test hygiene

Only write a test if it is **crucial** — it must guard real, high-risk behavior (core business logic, auth/security boundaries, data integrity, or subtle edge cases where a regression would matter). Do not write tests for tests' sake. If a change is trivial, mechanical, visual-only, or non-behavioral, skip Phase 2 (Red) with human confirmation at the Phase 1 checkpoint.

Prefer a small number of fast, high-signal behavioral tests over exhaustive matrices. Do not write:

- **Tests for trivial glue, constants, or static config** (for example, pinning constant values/maps, asserting env var descriptions exist just to satisfy mutation scores, or shell-stubbing one-line `package.json` scripts).
- **Heavy subprocess, container-emulation, or repeated build harnesses** when a fast in-process unit test covers the logic, or when CI already tests the real artifact (such as the `images` job).
- **One-off historical migration tests** that pin DDL of already-applied Alembic revisions (keep only general migration-graph/env checks).
- **Tombstone tests** asserting that deleted code, endpoints, modules, or files no longer exist.
- **Prose, comment, or documentation regex tests** (for example, matching wording in `AGENTS.md`, `README.md`, `.env.example`, or docstrings).
- **Self-tests of test-only helpers** (fixtures, factories, or utilities that exist only to support tests).
- **Source-text grepping that duplicates static gates** (linters, typecheckers, `import-linter`, `tach`, or `dependency-cruiser`).
- **Generated-client codegen tests** that test auto-generated client output rather than application behavior.
- **Duplicate per-story copies of existing test matrices** — extend existing parametrized tests instead of appending parallel per-story test blocks.

## Branches and pull requests

- Work on a branch named `story/<story-id>` branched from `main`. Never commit to or merge into `main` directly.
- Every change reaches `main` through a pull request, and every pull request needs at least one human approval.
- Agents may open pull requests and respond to review comments. Agents must not approve their own work, merge, or force-push a branch under review.
- Keep pull requests small. One story per pull request, and split it if the diff is hard to review.

## Pull request contents

Every pull request includes:

- **Summary:** what changed and why, linked to the story file in `backlog/`.
- **Acceptance criteria status:** each criterion marked as met, with the test or code that shows it.
- **Quality gate results:** the test, lint, typecheck, and mutation commands run (per `AGENTS.md`), and their outcome.
- **Independent review findings:** the Gemini Neon (`agy`) review verdict, including any critical findings and how they were resolved or deferred.
- **Open questions and risks:** anything a human reviewer should look at closely.
- **Out of scope:** anything deliberately not done or deferred to follow-up stories.

Reviewers check the tests against the acceptance criteria before reading the implementation.

## Review and merge

- A human reviewer owns the merge decision. Independent review results from `agy` inform the decision but do not replace it.
- Review comments are addressed in new commits on the same branch. Do not rewrite history after review starts.
- Merge to `main` only after human approval and passing checks. Squash or merge commits are both acceptable, as long as the story ID appears in the commit message.

## Escalation

- If review feedback cannot be resolved cleanly, or an acceptance criterion cannot be met within the story's scope, stop and open a draft PR marked "needs human" with the blocker documented.
- Never work around a failing quality gate by changing the gate.
