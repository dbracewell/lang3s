#!/usr/bin/env bash
# Human-only step. Approves a story so the driver will run it.
# Usage: scripts/approve-story.sh <story-id>
# Run it yourself after reading the story. Agents must never run it.
set -euo pipefail

STORY="${1:?usage: approve-story.sh <story-id>}"
cd "$(dirname "$0")/.."
source scripts/story-lib.sh
source workflow.env 2>/dev/null || true

F="backlog/$STORY.md"
[ -f "$F" ] || { echo "No story file at $F"; exit 1; }

if ! problems=$(check_structure "$F"); then
  echo "Not approved. Fix these first:"
  echo "$problems"
  exit 1
fi

HASH=$(story_hash "$F")
BY=$(git config user.name 2>/dev/null || echo "unknown")

sed -i.bak \
  -e "s|^status:.*|status: approved|" \
  -e "s|^approved_by:.*|approved_by: $BY|" \
  -e "s|^approved_hash:.*|approved_hash: $HASH|" "$F"
rm -f "$F.bak"

echo "Approved $F by $BY. Any later edit to the story will require re-approval."
echo "Commit the approval so it's recorded: git add $F && git commit -m 'Approve story $STORY'"
