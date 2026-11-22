status: approved
approved_by: David Bracewell
approved_hash: 5210ce1f07f7cf2e2963cf2881fcd1f49b86d75664fbd7211e274ddc0ca2e99b

# 003-frontend-env-example The frontend .env.example lists every variable the app requires
Depends on: none

## User story

As a Lang3s developer setting up the frontend, I want `frontend/.env.example` to list and explain every variable that `frontend/src/env.ts` requires, so that `cp .env.example .env` gives me a file the app accepts once I fill in the secrets, and a new variable can't go undocumented.

## Acceptance criteria

- [ ] `frontend/.env.example` has exactly one `NAME=` assignment line for each key of `variables` exported from `frontend/src/env.ts`, including `PUBLIC_BACKEND_URL`, and no assignment for any other name.
- [ ] Each assignment line is directly preceded by one or more `#` comment lines that say what the variable is for.
- [ ] The non-secret variables have working local-development values: `AUTH_DATABASE_URL=local.db`, `ORIGIN=http://localhost:5173`, and `PUBLIC_BACKEND_URL=http://localhost:23000`.
- [ ] `BETTER_AUTH_SECRET` and `ADMIN_PASSPHRASE` have empty values (`NAME=""`), and each one's comment says to generate a value with `openssl rand -hex 32`.
- [ ] `frontend/src/env-example.test.ts` (Vitest, node environment) imports `variables` from `./env.ts` and reads `frontend/.env.example`. It fails with a message naming each key missing from the file, each extra key, and each key assigned more than once, so adding a variable to `env.ts` without documenting it fails `pnpm test`.

## Out of scope

- Changes to `frontend/src/env.ts`, `mprocs.yaml`, or `frontend/README.md`.
- Backend environment files and settings.
- Real secret values, or tooling that generates `.env` files.
