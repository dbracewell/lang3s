#!/usr/bin/env bash
# Orchestrates one story: approval check -> red tests -> implementation behind gates
# -> automated review -> pull request. It never merges. Every change reaches main
# through a human-approved pull request.
# Usage: scripts/run-story.sh <story-id>     e.g. scripts/run-story.sh 001-login-form
set -euo pipefail

STORY="${1:?usage: run-story.sh <story-id>}"
cd "$(dirname "$0")/.."
source workflow.env
source scripts/story-lib.sh
BRANCH="story/$STORY"
PR_BODY="/tmp/pr-body-$STORY.md"
STORY_FILE="backlog/$STORY.md"

run_role() {  # $1 = agent name, $2 = prompt
  local role="$1" prompt="$2"
  if [ "$TOOL" = "claude" ]; then
    claude -p "Use the $role subagent. $prompt" \
      --allowedTools "Read,Write,Edit,Grep,Glob,Bash(git:*),Bash(npm:*),Bash(npx:*)"
  else
    opencode run --agent "$role" "$prompt"
  fi
}

outside_tests() {  # changed or new files that are not under the tests directory
  git status --porcelain | awk '{print $NF}' | grep -vE "^$TESTS_DIR/" || true
}

passed() { [ -f "$1" ] && jq -e '.verdict == "PASS"' "$1" >/dev/null; }

write_pr_body() {  # $1 = status line
  {
    echo "## Status"
    echo "$1"
    echo
    echo "## Story"
    echo "$STORY_FILE (approved by $(sed -n 's/^approved_by: //p' "$STORY_FILE"))"
    echo
    echo "## Summary"
    if [ -f "handoff/$STORY.md" ]; then cat "handoff/$STORY.md"; else echo "_No handoff note was written._"; fi
    echo
    echo "## Checks run by the driver"
    echo "- Story structure and size: passed"
    echo "- Story validator: $(passed "reviews/$STORY.story.json" && echo passed || echo "not passed")"
    echo "- Tests: \`$TEST_CMD\`"
    echo "- Lint and audit: \`$LINT_CMD\`"
    echo "- Mutation: \`$MUTATE_CMD\`"
    echo "- Story and test files unchanged after implementation: yes"
    echo "- Diff size limit: $MAX_DIFF_LINES changed lines"
    echo
    echo "## Story validator"
    if [ -f "reviews/$STORY.story.json" ]; then printf '```json\n%s\n```\n' "$(cat "reviews/$STORY.story.json")"; else echo "_No verdict file._"; fi
    echo
    echo "## Story reviewer"
    if [ -f "reviews/$STORY.review.json" ]; then printf '```json\n%s\n```\n' "$(cat "reviews/$STORY.review.json")"; else echo "_No verdict file._"; fi
    echo
    echo "## Security reviewer"
    if [ -f "reviews/$STORY.security.json" ]; then printf '```json\n%s\n```\n' "$(cat "reviews/$STORY.security.json")"; else echo "_No verdict file._"; fi
    echo
    echo "## Reviewer focus"
    echo "Check the tests against the acceptance criteria before reading the implementation."
  } > "$PR_BODY"
}

# Guard: refuse to run if the repo can't open pull requests
command -v gh >/dev/null || { echo "gh CLI is required to open pull requests."; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "gh is not authenticated. Run: gh auth login"; exit 1; }

# Guard: a human must approve the story, and the approved content must be unchanged
[ -f "$STORY_FILE" ] || { echo "No story file at $STORY_FILE"; exit 1; }
grep -q '^status: approved$' "$STORY_FILE" \
  || { echo "Story $STORY is not approved. A human must run scripts/approve-story.sh $STORY."; exit 1; }
APPROVED_HASH=$(sed -n 's/^approved_hash: //p' "$STORY_FILE")
[ "$(story_hash "$STORY_FILE")" = "$APPROVED_HASH" ] \
  || { echo "Story $STORY changed after approval. A human must re-approve it."; exit 1; }

# Guard: mechanical structure and size checks
if ! problems=$(check_structure "$STORY_FILE"); then
  echo "Story $STORY is not ready:"; echo "$problems"; exit 1
fi

git switch "$BRANCH" 2>/dev/null || git switch -c "$BRANCH" main

# Guard: a model checks for vague or untestable criteria before any tests are written
rm -f "reviews/$STORY.story.json"
run_role story-validator "Assess $STORY_FILE for clarity, testability, and scope. Write reviews/$STORY.story.json."
if ! passed "reviews/$STORY.story.json"; then
  echo "Story validator rejected $STORY:"
  cat "reviews/$STORY.story.json" 2>/dev/null || echo "(no verdict file was written)"
  exit 1
fi

# Red phase: tests come from the acceptance criteria, before any implementation
run_role test-writer "Write failing tests for $STORY_FILE."
[ -z "$(outside_tests)" ] || { echo "test-writer changed non-test files"; exit 1; }
if $TEST_CMD >/dev/null 2>&1; then
  echo "Tests pass before implementation, so they test nothing. Stopping."; exit 1
fi
git add "$TESTS_DIR"
git commit -q -m "Red tests for $STORY"
TEST_SHA=$(git rev-parse HEAD)

# Green phase: implement behind gates, up to MAX_ROUNDS
feedback="none"
for round in $(seq 1 "$MAX_ROUNDS"); do
  run_role implementer "Make the tests in $TESTS_DIR pass for $STORY_FILE. Previous feedback: $feedback"
  git add -A
  git commit -q -m "Implement $STORY (round $round)" || true

  if ! git diff --quiet "$TEST_SHA" HEAD -- "$TESTS_DIR" "$STORY_FILE"; then
    feedback="Test or story files were modified. Revert all changes under $TESTS_DIR and to $STORY_FILE."; continue
  fi

  # Scope gate: a diff this large means the story should have been split
  size=$(git diff --numstat main...HEAD -- . ':!tests' ':!backlog' ':!handoff' ':!reviews' \
    | awk '{s += $1 + $2} END {print s + 0}')
  if [ "$size" -gt "$MAX_DIFF_LINES" ]; then
    echo "Diff is $size changed lines; the limit is $MAX_DIFF_LINES. The story is too big. Split it, then re-approve."
    exit 1
  fi

  if ! $TEST_CMD >/tmp/test.log 2>&1; then
    feedback="Tests failing: $(tail -50 /tmp/test.log)"; continue
  fi
  if ! sh -c "$LINT_CMD" >/tmp/lint.log 2>&1; then
    feedback="Lint or audit failed: $(tail -50 /tmp/lint.log)"; continue
  fi
  if ! $MUTATE_CMD >/tmp/mutate.log 2>&1; then
    feedback="Surviving mutants, so tests are too weak: $(tail -80 /tmp/mutate.log)"; continue
  fi

  # Review phase: verdicts are read from files, not from the agent's claims
  rm -f "reviews/$STORY.review.json" "reviews/$STORY.security.json"
  run_role story-reviewer "Review $STORY_FILE against git diff main...HEAD. Write reviews/$STORY.review.json."
  run_role security-reviewer "Security review of git diff main...HEAD for $STORY_FILE. Write reviews/$STORY.security.json."

  if [ -n "$(git status --porcelain -- . ':!reviews' ':!handoff')" ]; then
    echo "A reviewer modified source files. Stopping."; exit 1
  fi

  if passed "reviews/$STORY.review.json" && passed "reviews/$STORY.security.json"; then
    # Passing gates open a PR for a human. The driver never merges.
    git add reviews handoff
    git commit -q -m "Reviews and handoff for $STORY" || true
    git push -u origin "$BRANCH"
    write_pr_body "Ready for human review. Automated gates passed in round $round."
    gh pr create --base "$PR_BASE" --head "$BRANCH" \
      --title "Story $STORY" --body-file "$PR_BODY"
    echo "Pull request opened for $STORY. A human must review and merge it."
    exit 0
  fi
  feedback="Review failures: $(cat "reviews/$STORY.review.json" "reviews/$STORY.security.json" 2>/dev/null || true)"
done

# Out of rounds: open a draft PR so a human sees the blocker, and stop
git add -A
git commit -q -m "Work in progress for $STORY, needs human" || true
git push -u origin "$BRANCH"
write_pr_body "NEEDS HUMAN. Automated gates did not pass after $MAX_ROUNDS rounds. Last feedback: $feedback"
gh pr create --draft --base "$PR_BASE" --head "$BRANCH" \
  --title "[needs human] Story $STORY" --body-file "$PR_BODY"
echo "Story $STORY needs a human. A draft pull request was opened."
exit 1
