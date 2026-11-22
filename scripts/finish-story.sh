#!/usr/bin/env bash
# Human-only step. Marks a story done after its pull request is merged, and opens a PR with that change.
# Usage: scripts/finish-story.sh <story-id>
# Run it yourself after merging the story's PR. Agents must never run it.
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
STORY_BRANCH="story/$STORY"
DONE_BRANCH="chore/story-$STORY-done"

command -v gh >/dev/null || { echo "gh is not installed."; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "gh is not authenticated. Run: gh auth login"; exit 1; }
[ -z "$(git status --porcelain)" ] || { echo "Your working tree has uncommitted changes. Commit or stash them first."; exit 1; }

echo "Updating $BASE..."
git checkout -q "$BASE"
git pull -q --ff-only

[ -f "$F" ] || { echo "No story file at $F"; exit 1; }

if grep -q '^status: done$' "$F"; then
  echo "$STORY is already marked done."; exit 0
fi
grep -q '^status: approved$' "$F" \
  || { echo "$STORY is not approved, so it can't be done. Its status is: $(sed -n 's/^status: //p' "$F")"; exit 1; }
[ "$(sed -n 's/^approved_hash: //p' "$F")" = "$(story_hash "$F")" ] \
  || { echo "$STORY changed after it was approved. Re-approve it before marking it done."; exit 1; }

# The story's pull request must be merged into the base branch
PR=$(gh pr list --head "$STORY_BRANCH" --base "$BASE" --state merged --json number --jq '.[0].number // empty')
[ -n "$PR" ] || { echo "No merged pull request from $STORY_BRANCH into $BASE. Merge it first."; exit 1; }

git show-ref --verify --quiet "refs/heads/$DONE_BRANCH" \
  && { echo "Branch $DONE_BRANCH already exists. Delete it or open its PR."; exit 1; }

git checkout -q -b "$DONE_BRANCH"
sed -i.bak -e "s|^status:.*|status: done|" "$F"
rm -f "$F.bak"
git add "$F"
git commit -q -m "Mark story $STORY done (#$PR)"
git push -q -u origin "$DONE_BRANCH"

URL=$(gh pr create --base "$BASE" --head "$DONE_BRANCH" \
  --title "Mark story $STORY done" \
  --body "Story $STORY was delivered in #$PR. This sets its status to \`done\`. The approval hash is unchanged, because the hash ignores the status line.")

# Tidy up the local story branch. -d refuses unless it's fully merged.
git checkout -q "$BASE"
git branch -d "$STORY_BRANCH" >/dev/null 2>&1 && echo "Deleted local branch $STORY_BRANCH."

echo "Opened $URL"
echo "Merge it, then run: git checkout $BASE && git pull"
