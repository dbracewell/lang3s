status: approved
approved_by: David Bracewell
approved_hash: 80019a75e3272607552a08c7bf92a9f206b40b29a55ff3f9f93cf2370d2267d0

# 018-mutate-gate-special-paths The mutation gate mutates frontend source files whose paths contain quotes, backslashes, or glob characters
Depends on: 017-mutate-gate-edge-cases

## User story
As a Lang3s developer, I want `pnpm run mutate` to mutate every changed frontend source file, including SvelteKit dynamic route files such as `src/routes/(main)/documents/[id]/+page.server.ts`, so that a story touching those files is mutation-tested instead of silently skipped or failing.

## Acceptance criteria
- [ ] `scripts/mutate.sh` passes a changed frontend source file whose name contains a double quote (`"`) or a backslash (`\`) to `--mutate` with its name unchanged. Today git C-quotes these names and the script drops them.
- [ ] `pnpm run mutate` on a branch that changes a file under a directory named `[id]` makes Stryker mutate that file. Today Stryker reads `[id]` in `--mutate` as a glob character class and matches no file.
- [ ] `pnpm run mutate` on a branch that changes a file under a directory named `(main)` makes Stryker mutate that file.
- [ ] A repo test covers the quote and backslash cases above in a temporary git work tree.

## Out of scope
- Changing the mutation score thresholds or the `mutate` globs in `frontend/stryker.config.mjs`.
- Adding a Python mutation tool.
- File names containing newlines.
