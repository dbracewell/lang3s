#!/usr/bin/env bash
# Shared story checks. Sourced by approve-story.sh and finish-story.sh.

PR_BASE="${PR_BASE:-main}"
MAX_CRITERIA="${MAX_CRITERIA:-10}"
MAX_STORY_WORDS="${MAX_STORY_WORDS:-1000}"

# Hash of the story content, ignoring the approval fields so approving doesn't change it
story_hash() {  # $1 = story file
  grep -vE '^(status|approved_by|approved_hash):' "$1" | sha256sum | cut -d' ' -f1
}

# Mechanical checks that need no model. Prints each problem; returns 1 if any.
check_structure() {  # $1 = story file
  local f="$1" problems=0 criteria words
  local max_criteria="${MAX_CRITERIA:-6}" max_words="${MAX_STORY_WORDS:-400}"

  if ! grep -q '^status: ' "$f"; then
    echo "missing 'status:' line"; problems=1
  fi

  criteria=$(grep -cE '^- \[ \]' "$f" || true)
  if [ "$criteria" -lt 1 ]; then
    echo "no acceptance criteria (use '- [ ] ...' lines)"; problems=1
  fi
  if [ "$criteria" -gt "$max_criteria" ]; then
    echo "$criteria acceptance criteria; the limit is $max_criteria. Split the story."; problems=1
  fi

  words=$(wc -w < "$f" | tr -d ' ')
  if [ "$words" -gt "$max_words" ]; then
    echo "$words words; the limit is $max_words. Split the story."; problems=1
  fi

  if grep -qiE 'TBD|TODO|<[a-z /-]+>' "$f"; then
    echo "contains placeholders (TBD, TODO, or <angle-bracket> text)"; problems=1
  fi

  return "$problems"
}
