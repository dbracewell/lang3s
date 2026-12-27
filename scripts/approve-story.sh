#!/usr/bin/env bash
# Human-only step. Approves a story so it can be implemented with /tdd, and opens a PR with the approval.
# Usage: scripts/approve-story.sh <story-id>
# Run it yourself after reading the story. Agents must never run it.
set -euo pipefail

prefix="${1:?usage: approve-story.sh <story-id>}"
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

git show-ref --verify --quiet "refs/heads/$APPROVE_BRANCH" \
  && { echo "Branch $APPROVE_BRANCH already exists. Delete it or open its PR."; exit 1; }

# Build the approval commit in a throwaway worktree on an up-to-date base, so other drafts and
# uncommitted work in your checkout are left alone and only this story goes into the PR.
echo "Updating $BASE..."
git fetch -q origin "$BASE"

WT=$(mktemp -d "${TMPDIR:-/tmp}/approve-$STORY.XXXXXX")
cleanup() { git worktree remove --force "$WT" >/dev/null 2>&1 || rm -rf "$WT"; }
trap cleanup EXIT
git worktree add -q -b "$APPROVE_BRANCH" "$WT" "origin/$BASE"

cp "$F" "$WT/$F"
HASH=$(story_hash "$WT/$F")
BY=$(git config user.name 2>/dev/null || echo "unknown")

sed -i.bak \
  -e "s|^status:.*|status: approved|" \
  -e "s|^approved_by:.*|approved_by: $BY|" \
  -e "s|^approved_hash:.*|approved_hash: $HASH|" "$WT/$F"
rm -f "$WT/$F.bak"

echo "Approved $F by $BY. Any later edit to the story will require re-approval."

git -C "$WT" add "$F"
git -C "$WT" commit -q -m "Approve story $STORY [skip ci]"
git -C "$WT" push -q -u origin "$APPROVE_BRANCH"

URL=$(gh pr create --base "$BASE" --head "$APPROVE_BRANCH" \
  --title "Approve story $STORY [skip ci]" \
  --body "Approves [$F]($F) (hash \`$HASH\`, by $BY). Merge this into \`$BASE\` before starting work with \`/tdd $STORY\`.")

# An untracked draft would block the later pull of the approved file. It now lives on $APPROVE_BRANCH.
if [ -z "$(git ls-files -- "$F")" ]; then
  rm -f "$F"
  echo "Removed the local draft $F; the approved copy is on $APPROVE_BRANCH."
fi

echo "Opened $URL"
gh pr merge "$URL" --admin
echo "After it merges run: git checkout $BASE && git pull && claude (then /tdd $STORY)"
