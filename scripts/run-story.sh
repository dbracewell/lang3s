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

run_role() {  # coding roles (test-writer, implementer). $1 = agent name, $2 = prompt
  local role="$1" prompt="$2"
  if [ "$CODE_TOOL" = "claude" ]; then
    claude -p "Use the $role subagent. $prompt" \
      --allowedTools "Read,Write,Edit,Grep,Glob,Bash(git:*),Bash(pnpm:*),Bash(uv:*),Bash(npm:*),Bash(npx:*)"
  else
    opencode run --agent "$role" "$prompt"
  fi
}

# Pull the verdict object out of an `agy --output-format json` envelope. Prefer structured_output;
# agy 1.5 with a custom --agent leaves it unset and puts the JSON in `response` (fenced, sometimes
# repeated), so fall back to the last JSON object found there.
extract_verdict() {  # $1 = agy json envelope
  jq -e '.structured_output // empty' "$1" 2>/dev/null \
    || jq -r '.response // empty' "$1" | sed '/^[[:space:]]*```/d' | jq -s -e 'map(objects) | last'
}

review_role() {  # review roles. $1 = agent name, $2 = verdict file to write, $3 = prompt
  local role="$1" out="$2" prompt="$3" raw verdict
  raw="$(mktemp)"; verdict="$(mktemp)"
  rm -f "$out"
  if [ "$REVIEW_TOOL" = "agy" ]; then
    # Reviewers never write files. The driver writes the verdict from their schema-shaped output.
    agy -p "$prompt" --agent "$role" --model "$REVIEW_MODEL" --sandbox \
      --output-format json --json-schema scripts/review-verdict.schema.json \
      --print-timeout "$REVIEW_TIMEOUT" > "$raw" || true
    if extract_verdict "$raw" > "$verdict" 2>/dev/null \
      && jq -e '(.verdict == "PASS" or .verdict == "FAIL") and (.findings | type) == "array"' "$verdict" >/dev/null; then
      jq --arg reviewer "$role ($REVIEW_TOOL $REVIEW_MODEL)" '. + {reviewer: $reviewer}' "$verdict" > "$out"
    else
      # Fail closed: an unreadable review is a failed review.
      jq -n --arg reviewer "$role ($REVIEW_TOOL $REVIEW_MODEL)" --arg detail "$(head -c 2000 "$raw")" \
        '{verdict: "FAIL", reviewer: $reviewer, summary: "Reviewer output could not be parsed as a verdict.",
          findings: [{severity: "blocker", issue: $detail}]}' > "$out"
    fi
  else
    run_role "$role" "$prompt Write the verdict as JSON matching scripts/review-verdict.schema.json to $out."
  fi
  rm -f "$raw" "$verdict"
}

review_context() {  # story text plus the branch diff, for reviewer prompts
  printf '## Story (%s)\n\n%s\n\n## Diff (git diff %s...HEAD, lockfiles omitted)\n\n```diff\n%s\n```\n' \
    "$STORY_FILE" "$(cat "$STORY_FILE")" "$PR_BASE" \
    "$(git diff "$PR_BASE"...HEAD -- . ':(exclude,glob)**/pnpm-lock.yaml' ':(exclude,glob)**/uv.lock')"
}

# Human-readable list of test locations for agent prompts, and the same pathspecs as excludes.
TEST_LOCATIONS="${TEST_PATHS[*]}"
TEST_EXCLUDES=()
for p in "${TEST_PATHS[@]}"; do TEST_EXCLUDES+=("${p/#:(glob)/:(exclude,glob)}"); done

changed_files() {  # changed or new files (each untracked file listed) matching the given pathspecs
  git status --porcelain --untracked-files=all -- "$@" | awk '{print $NF}' | sort -u
}

outside_tests() {  # changed or new files that are not tests; driver output dirs don't count
  comm -23 <(changed_files . ':!reviews' ':!handoff') <(changed_files "${TEST_PATHS[@]}")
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
command -v jq >/dev/null || { echo "jq is required to read reviewer verdicts."; exit 1; }
command -v "$CODE_TOOL" >/dev/null || { echo "$CODE_TOOL CLI is required for the coding roles."; exit 1; }
if [ "$REVIEW_TOOL" = "agy" ]; then
  command -v agy >/dev/null || { echo "agy (Antigravity CLI) is required for the review roles."; exit 1; }
  # Fail fast if the reviewer agents aren't discoverable, rather than after the tests are written.
  agents=$(agy agents 2>/dev/null) || { echo "agy agents failed. Run an interactive agy session once to sign in."; exit 1; }
  for a in story-validator story-reviewer security-reviewer; do
    grep -qx "$a" <<<"$agents" || { echo "agy can't find the $a agent (.agents/agents/$a.md)."; exit 1; }
  done
fi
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
review_role story-validator "reviews/$STORY.story.json" \
  "Assess this story for clarity, testability, and scope.

## Story ($STORY_FILE)

$(cat "$STORY_FILE")"
if ! passed "reviews/$STORY.story.json"; then
  echo "Story validator rejected $STORY:"
  cat "reviews/$STORY.story.json" 2>/dev/null || echo "(no verdict file was written)"
  exit 1
fi

# Red phase: tests come from the acceptance criteria, before any implementation
run_role test-writer "Write failing tests for $STORY_FILE. Put them only in paths matching: $TEST_LOCATIONS"
if [ -n "$(outside_tests)" ]; then
  echo "test-writer changed non-test files:"; outside_tests; exit 1
fi
if $TEST_CMD >/dev/null 2>&1; then
  echo "Tests pass before implementation, so they test nothing. Stopping."; exit 1
fi
# Only test files changed (checked above), so stage everything except the driver's output dirs.
git add -A -- . ':!reviews' ':!handoff'
git commit -q -m "Red tests for $STORY"
TEST_SHA=$(git rev-parse HEAD)

# Green phase: implement behind gates, up to MAX_ROUNDS
feedback="none"
for round in $(seq 1 "$MAX_ROUNDS"); do
  run_role implementer "Make the failing tests for $STORY_FILE pass without changing any test file ($TEST_LOCATIONS). Previous feedback: $feedback"
  git add -A
  git commit -q -m "Implement $STORY (round $round)" || true

  if ! git diff --quiet "$TEST_SHA" HEAD -- "${TEST_PATHS[@]}" "$STORY_FILE"; then
    feedback="Test or story files were modified. Revert all changes to files matching $TEST_LOCATIONS and to $STORY_FILE."; continue
  fi

  # Scope gate: a diff this large means the story should have been split.
  # Tests, lockfiles, and the driver's own files don't count.
  size=$(git diff --numstat "$PR_BASE"...HEAD -- . "${TEST_EXCLUDES[@]}" ':!backlog' ':!handoff' ':!reviews' \
    ':(exclude,glob)**/pnpm-lock.yaml' ':(exclude,glob)**/uv.lock' \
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
  context="$(review_context)"
  review_role story-reviewer "reviews/$STORY.review.json" \
    "Review this story branch against its acceptance criteria. The handoff note is handoff/$STORY.md.

$context"
  review_role security-reviewer "reviews/$STORY.security.json" \
    "Security review of this story branch.

$context"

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
