status: approved
approved_by: David Bracewell
approved_hash: facf2aeaadeb6734f2738ec3c4f88836b62951d92176b159d35262202c6b051a

# 203-npm-alerts-december Clear the open npm security alerts
Depends on: none

## User story
As the maintainer, I want the known vulnerable npm tools updated so that the first release starts without open security alerts.

## Context
On 2026-12-31 Dependabot lists two alerts, both for development tools that are not in the images:
- `js-yaml` 4.3.2: high (GHSA-2xrw-5p2q-h55j), memory exhaustion. Fixed in 4.3.3. It comes from `@hey-api/openapi-ts`.
- `minimatch` 11.0.12: moderate (GHSA-p9q2-3w37-w9wr), slow patterns. Fixed in 11.0.25. It comes from ESLint, typescript-eslint and Stryker.

`pnpm audit` in the repo root also reports `pnpm` 12.3.4: critical (GHSA-jg5c-8mvg-5wph), files written outside the store. Fixed in 12.10.0. It needs `enable-global-virtual-store`, which Lang3s does not set.

Overrides in `frontend/pnpm-workspace.yaml` pin the first two. Without them, older vulnerable versions come back. No new automated tests are expected: the gates and the checks below cover it.

## Acceptance criteria
- [ ] The frontend lockfile has no `js-yaml` below 4.3.3 and no `minimatch` below 11.0.25. The comments of the overrides name the new advisories.
- [ ] The root `package.json` pins one `pnpm` 12 version, 12.10.0 or later, in both `packageManager` and `devEngines`, and the root lockfile has the same version.
- [ ] `pnpm audit` reports no known vulnerabilities in the repo root and in `frontend/`.
- [ ] `pnpm --filter @lang3s/frontend codegen` succeeds and produces the same client as before the change.
- [ ] `pnpm test`, `pnpm run lint` and `pnpm run typecheck` exit 0, `pnpm run mutate` starts and finds its files, and the frontend image builds.
- [ ] After merging, Dependabot shows both alerts as fixed, and none is dismissed by hand.

## Out of scope
- Other dependency upgrades, except packages that the three updates bring along.
- Running `pnpm audit` in CI.
