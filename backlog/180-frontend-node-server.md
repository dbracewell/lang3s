status: approved
approved_by: David Bracewell
approved_hash: 690bad2564d6c4464d9ca9d75f014171a6c381b84b85b946f07a67e86b719ab4

# 180-frontend-node-server Standalone frontend server that reads secret files
Depends on: none

## User story
As an operator, I want the frontend to run as a plain Node server that reads Docker secrets so that no secret has to be passed as an environment variable.

## Context
The frontend uses `adapter-auto`, which does not produce a standalone server. It reads settings only from the environment. The backend already falls back to `/run/secrets`. The auth database is migrated by the `auth` command line tool, a development dependency.

## Acceptance criteria
- [ ] `pnpm --filter @lang3s/frontend build` produces a server that starts with `node` using production dependencies only.
- [ ] When `BETTER_AUTH_SECRET`, `ADMIN_PASSPHRASE` or `SYSTEM_KEY` is unset or empty, its value is read from the file of the same name in `/run/secrets`, without the trailing newline. A non-empty environment variable wins.
- [ ] In production, if `BETTER_AUTH_SECRET` is found in neither place, the server exits with an error naming the setting and `/run/secrets`.
- [ ] No secret value appears in the build output, the logs or an error message.
- [ ] The build succeeds with no real secret present.
- [ ] Before accepting requests, the production server creates or migrates the auth database. Existing users, sessions and API keys are kept.
- [ ] If the auth database cannot be migrated, the server exits with a non-zero code instead of serving requests.
- [ ] On `SIGTERM` the server exits within 10 seconds, even with an open `/api/stream` connection.

## Out of scope
- The frontend image (184-frontend-image).
- Moving the auth database to Postgres.
