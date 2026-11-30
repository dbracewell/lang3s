#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
if [ ! -f ".tdd/review-request.md" ]; then
  echo "Missing .tdd/review-request.md. Run Phase 4 of /tdd first." >&2
  exit 1
fi

REQUEST_FILE="${1:-.tdd/review-request.md}"
OUTPUT_FILE="${2:-.tdd/review-feedback.md}"
BASE_BRANCH="${3:-main}"
MODEL="${GEMINI_MODEL:-gemini-4-neon}"

if [[ ! -f "$REQUEST_FILE" ]]; then
  echo "Error: Review request file not found at $REQUEST_FILE" >&2
  exit 1
fi

# 1. Capture tracked diff against base branch (excluding lockfiles & review artifacts)
TRACKED_DIFF=$(git diff "$BASE_BRANCH" -- . \
  ':!*.lock' \
  ':!uv.lock' \
  ':!pnpm-lock.yaml' \
  ':!package-lock.json' \
  ':!.tdd/*' \
  ':!backlog/*')

# 2. Capture any brand-new untracked files (excluding .tdd/, backlog/, and common noise)
UNTRACKED_FILES=$(git ls-files --others --exclude-standard -- . \
  ':!.tdd/*' \
  ':!backlog/*' \
  ':!*.lock')

UNTRACKED_BLOCK=""
if [[ -n "$UNTRACKED_FILES" ]]; then
  while IFS= read -r file; do
    [[ -f "$file" ]] || continue
    UNTRACKED_BLOCK+=$'\n'"--- NEW FILE: $file ---"$'\n'
    UNTRACKED_BLOCK+='```'$'\n'
    UNTRACKED_BLOCK+=$(cat "$file")
    UNTRACKED_BLOCK+=$'\n''```'$'\n'
  done <<< "$UNTRACKED_FILES"
fi

# 3. Assemble the complete self-contained prompt
PROMPT=$(cat <<EOF
You are a senior software engineer performing a strict TDD code review.
All relevant diffs and newly created files have already been gathered for you below.

CRITICAL INSTRUCTIONS:
- Do NOT attempt to call any tools, execute shell commands, or read/write files.
- Output ONLY the raw Markdown review starting with the first required section header. Do not wrap the entire response in a markdown code fence.
- Follow every evaluation criterion and section header requirement specified in the Review Request below.

=== REVIEW REQUEST ===
$(cat "$REQUEST_FILE")

=== GIT DIFF AGAINST $BASE_BRANCH ===
\`\`\`diff
$TRACKED_DIFF
\`\`\`

=== NEW UNTRACKED FILES ===
${UNTRACKED_BLOCK:-None}
EOF
)

# 4. Call Gemini API and write directly to output file
mkdir -p "$(dirname "$OUTPUT_FILE")"

gemini-api generate \
  -m "$MODEL" \
  --stream=false \
  "$PROMPT" > "$OUTPUT_FILE"

echo "Review written to $OUTPUT_FILE"
