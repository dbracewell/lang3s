status: approved
approved_by: David Bracewell
approved_hash: 14c436d47b73879828768f1982eaae744a1d7c1f5fdbbf8e85976a822a9e9a51

# 193-dependabot-alerts-december Clear the five open Dependabot alerts
Depends on: none

## User story
As the maintainer, I want the known vulnerable dependencies updated so that the repository can become public and releases are not blocked by the vulnerability scan.

## Context
On 2026-12-27 Dependabot lists five alerts:
- `cross-spawn` 7.0.6: one critical and two high (GHSA-ghv9-86vm-4v8m, GHSA-m6qr-m48x-3xhh, GHSA-w3gc-668g-rf8f), all command or argument injection on Windows. Fixed in 7.1.1.
- `semver` 7.8.4: one moderate (GHSA-rfgr-cjwv-66j6). Fixed in 7.8.6.
- `transformers` 5.22.1: one high, in its `serve` command (GHSA-p9cj-vqc4-6qf6). Fixed in 5.25.0. Lang3s does not use that command.

`cross-spawn` and `semver` come only from `@hey-api/shared`, which the development tool `@hey-api/openapi-ts` uses to generate the API client. It asks for exact versions, and the latest release still does, so an override in `frontend/pnpm-workspace.yaml` is needed. Safe versions of both are already in the lockfile. Updating `transformers` also moves `gliner` to 0.2.31. No new automated tests are expected: the existing gates and the checks below cover it.

## Acceptance criteria
- [ ] The frontend lockfile has no `cross-spawn` below 7.1.1 and no `semver` 7.x below 7.8.6. The overrides apply only to `@hey-api/shared`, with a comment naming the advisories.
- [ ] `pnpm --filter @lang3s/frontend codegen` succeeds and produces the same client as before the change.
- [ ] The backend lockfile has `transformers` 5.25.0 or later. Any other package that changes is listed in the pull request with the reason, and `torch` does not change.
- [ ] With the real models, a sample document gives the same entities, coreference clusters, phrase chunks and events before and after the update. Any difference is listed in the pull request.
- [ ] `pnpm test`, `pnpm run lint` and `pnpm run typecheck` exit 0.
- [ ] After merging, Dependabot shows all five alerts as fixed, and none is dismissed by hand.

## Out of scope
- Other dependency upgrades.
- Replacing `@hey-api/openapi-ts`.
