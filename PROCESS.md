# Delivery process

## Work items
- All work starts from a user story in `backlog/`. Each story has a user-facing goal and testable acceptance criteria.
- A story is done only when every acceptance criterion has a passing test and a human has approved the pull request.
- After the story's pull request is merged, mark it done with `scripts/finish-story.sh <id>`. It sets `status: done` and opens a pull request with that change. Don't tick the criteria boxes: they are part of the approved text, so ticking them breaks the approval hash.
- Scope is fixed by the story. Work outside it goes into a new story, not into the current branch.

## Story approval
- A story must be approved by a human before any agent works on it. Approve with `scripts/approve-story.sh <id>` after reading the story. It records the approval on a `chore/story-<id>-approved` branch and opens a pull request. Merge it before running the story, because the driver branches from `main`.
- Approval covers the exact story text. Any later edit requires re-approval.
- Stories are rejected if they have placeholders, more than the configured number of criteria, more than the configured word limit, or criteria that a validator finds vague or untestable.
- Stories are sized to one user-facing behavior. If a story can't be done within the diff limit, split it into smaller stories and approve each one.
- Agents may draft stories but never approve them, and never change a story after approval.

## Test-driven development
- Tests come first. Tests are written from the acceptance criteria before any implementation.
- Confirm new tests fail before implementing, and that they fail for the right reason.
- Do not edit or delete tests to make them pass. If a test is wrong, explain why in the PR description and let a human decide.
- Keep test coverage on new behavior, including failure cases and security-relevant paths.

## Branches and pull requests
- Work on a branch named `story/<story-id>`. Never commit to or merge into `main` directly.
- Every change reaches `main` through a pull request, and every pull request needs at least one human approval.
- Agents may open pull requests and respond to review comments. Agents must not approve their own work, merge, or force-push a branch under review.
- Keep pull requests small. One story per pull request, and split it if the diff is hard to review.

## Pull request contents
Every pull request includes:
- **Summary:** what changed and why, linked to the story file.
- **Acceptance criteria status:** each criterion marked as met, with the test or code that shows it.
- **Test results:** the test, lint, and mutation commands run, and their outcome.
- **Automated review findings:** the story reviewer and security reviewer verdicts, including failures and how they were resolved.
- **Open questions and risks:** anything a human reviewer should look at closely.
- **Out of scope:** anything deliberately not done.

Reviewers check the tests against the acceptance criteria before reading the implementation.

## Review and merge
- A human reviewer owns the merge decision. Automated review results inform the decision but do not replace it.
- Review comments are addressed in new commits on the same branch. Do not rewrite history after review starts.
- Merge to `main` only after approval and passing checks. Squash or merge commits are both acceptable, as long as the story ID appears in the commit message.

## Escalation
- After the maximum number of review rounds, or when an acceptance criterion cannot be met, the driver opens a draft PR marked "needs human" with the blocker.
- Never work around a failing gate by changing the gate.
