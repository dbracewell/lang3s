#!/usr/bin/env bash
# Mutation gate. Mutates only the source files the current branch changed relative to the base
# branch, so the run stays fast and scoped to the story. Exits non-zero when the mutation score
# is below the threshold in frontend/stryker.config.mjs. Untracked (new, unstaged) files count as
# changed too, unless gitignored.
# Usage: scripts/mutate.sh [base-branch]     (default: $PR_BASE, else main)
set -euo pipefail

cd "$(dirname "$0")/.."
BASE="${1:-${PR_BASE:-main}}"

changed() {  # committed, uncommitted, and untracked changes on this branch, existing files only
  { git diff --name-only --diff-filter=d "$BASE"...HEAD
    git diff --name-only --diff-filter=d HEAD
    git ls-files --others --exclude-standard --full-name; } \
    | sort -u
}

# Frontend: TypeScript sources Stryker can mutate. Tests, generated code, and shadcn
# primitives are skipped, matching the `mutate` globs in stryker.config.mjs.
frontend_files=$(changed \
  | grep -E '^frontend/src/.+\.(ts|js)$' \
  | grep -vE '\.(test|spec|e2e)\.(ts|js)$|\.d\.ts$|^frontend/src/lib/clients/|^frontend/src/lib/components/ui/' \
  | sed 's|^frontend/||' \
  | paste -sd, - || true)

if [ -n "$frontend_files" ]; then
  echo "Frontend mutation testing: $frontend_files"
  # Stryker runs Vite from a sandbox under frontend/.stryker-tmp/, where vite.config.ts's relative
  # env.dir ("..") no longer points at the repo root. Point it at the repo-root .env explicitly.
  export LANG3S_ENV_DIR="$PWD"
  pnpm --filter @lang3s/frontend exec stryker run --mutate "$frontend_files"
else
  echo "Frontend: no mutable source files changed. Skipping."
fi

# Backend: Stryker has no Python support and no Python mutation tool is configured yet.
backend_files=$(changed | grep -E '^backend/packages/[^/]+/src/.+\.py$' || true)
if [ -n "$backend_files" ]; then
  echo "Backend: $(echo "$backend_files" | wc -l | tr -d ' ') Python file(s) changed, but no Python mutation tool is configured. Not mutation-tested."
fi
