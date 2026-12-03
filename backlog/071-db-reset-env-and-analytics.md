status: approved
approved_by: David Bracewell
approved_hash: 9e374c90a61dc7395db542875a71d7f8c520cf9b81d23fbc9352045c714278b4

# 071-db-reset-env-and-analytics Developers can reset every data store from a blank slate with the root .env
Depends on: 015-db-nuke

## User story
As a Lang3s developer, I want `pnpm db:nuke --yes && pnpm db:push` to work with only the repo-root `.env` and to also delete the analytics Parquet files, so that a reset leaves no stale analytics data and no step fails for a missing environment variable.

## Acceptance criteria
- [ ] `pnpm --filter @lang3s/frontend auth:migrate` loads the repo-root `.env` the way `auth:nuke` does (`node --env-file-if-exists=../.env`), so `AUTH_DATABASE_URL` set only in that file reaches `src/lib/server/auth.ts`. A repo test asserts the script loads `../.env` and still runs `migrate --config src/lib/server/auth.ts --yes`.
- [ ] `python -m lang3s.services.db nuke --yes`, after the schema wipe commits, deletes the directory at `settings.analytics_data_dir` with everything in it (`CURRENT`, every `gen-*` generation, `_staging`, and the older root `annotations/` layout), logs that the analytics data was deleted, and exits 0. It also exits 0 when the directory does not exist.
- [ ] When the schema wipe fails, `nuke` exits non-zero and leaves the analytics directory untouched. When deleting the analytics directory raises an `OSError`, `nuke` exits non-zero and logs one error naming the exception class, without the full path.
- [ ] Without `--yes`, `nuke` deletes no analytics files.
- [ ] Tests use a temporary analytics directory and a mocked connection; root `db:push`, `db:update` and `db:nuke` keep their current order and their tests still pass.

## Out of scope
- Clearing Redis queues or the analytics update queue.
- Deleting downloaded models or any directory other than `analytics_data_dir`.
- Rebuilding analytics after the reset (the `/analytics/rebuild` endpoint does that).
- Changing the README.
