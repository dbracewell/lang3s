#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
if [ ! -f ".tdd/review-request.md" ]; then
  echo "Missing .tdd/review-request.md. Run Phase 4 of /tdd first." >&2
  exit 1
fi

prompt="Follow the instructions in .tdd/review-request.md"
agy -p "$prompt" --model "Gemini 4 Neon (High)"
