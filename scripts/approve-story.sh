#!/usr/bin/env bash
# Human-only step. Approves a story so it can be implemented with /tdd, and opens a PR with the approval.
# Usage: scripts/approve-story.sh <story-id>
# Run it yourself after reading the story. Agents must never run it.
set -euo pipefail

prefix="${1:?usage: finish-story.sh <story-id>}"
cd "$(dirname "$0")/.."
source scripts/story-lib.sh

shopt -s nullglob
matches=( "backlog/${prefix}"* )
shopt -u nullglob

# Validate the match count
if (( ${#matches[@]} == 0 )); then
    echo "Error: No file found in backlog/ starting with '$prefix'" >&2
    exit 1
elif (( ${#matches[@]} > 1 )); then
    echo "Error: Multiple files match '$prefix':" >&2
    printf "  %s\n" "${matches[@]}" >&2
    exit 1
fi

STORY=`basename "${matches[0]}"`
STORY="${STORY%.md}"
echo "Found: $STORY"

BASE="${PR_BASE:-main}"
F="backlog/$STORY.md"
APPROVE_BRANCH="chore/story-$STORY-approved"

command -v gh >/dev/null || { echo "gh is not installed."; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "gh is not authenticated. Run: gh auth login"; exit 1; }
[ -f "$F" ] || { echo "No story file at $F"; exit 1; }

if ! problems=$(check_structure "$F"); then
  echo "Not approved. Fix these first:"
  echo "$problems"
  exit 1
fi

# The story file may be new or edited (drafts usually start uncommitted). Nothing else may be.
others=$(git status --porcelain --untracked-files=all | awk '{print $NF}' | grep -vxF "$F" || true)
[ -z "$others" ] || { echo "Uncommitted changes besides $F. Commit or stash them first:"; echo "$others"; exit 1; }

git show-ref --verify --quiet "refs/heads/$APPROVE_BRANCH" \
  && { echo "Branch $APPROVE_BRANCH already exists. Delete it or open its PR."; exit 1; }

# Branch from an up-to-date base. Checkout and pull carry the uncommitted story file along.
echo "Updating $BASE..."
git checkout -q "$BASE"
git pull -q --ff-only

HASH=$(story_hash "$F")
BY=$(git config user.name 2>/dev/null || echo "unknown")

sed -i.bak \
  -e "s|^status:.*|status: approved|" \
  -e "s|^approved_by:.*|approved_by: $BY|" \
  -e "s|^approved_hash:.*|approved_hash: $HASH|" "$F"
rm -f "$F.bak"

echo "Approved $F by $BY. Any later edit to the story will require re-approval."

git checkout -q -b "$APPROVE_BRANCH"
git add "$F"
git commit -q -m "Approve story $STORY"
git push -q -u origin "$APPROVE_BRANCH"

URL=$(gh pr create --base "$BASE" --head "$APPROVE_BRANCH" \
  --title "Approve story $STORY" \
  --body "Approves [$F]($F) (hash \`$HASH\`, by $BY). Merge this into \`$BASE\` before starting work with \`/tdd $STORY\`.")

git checkout -q "$BASE"
echo "Opened $URL"
echo "Merge it, then run: git checkout $BASE && git pull && claude (then /tdd $STORY)"
