status: approved
approved_by: David Bracewell
approved_hash: b6de135ea9864694e6a91991918b4e29e79259037cdd1beb5a0bd1a4cbc11266

# 015-db-nuke Developers can wipe the Postgres and auth databases to start over
Depends on: 013-db-cli-connection-failure-redaction

## User story
As a Lang3s developer, I want `pnpm db:nuke --yes` to wipe the Postgres `public` schema and delete the auth SQLite database, so that I can rebuild both from a blank slate with `pnpm db:push`.

## Acceptance criteria
- [ ] `python -m lang3s.services.db nuke --yes` runs, in one transaction, `DROP SCHEMA public CASCADE`, `CREATE SCHEMA public`, `GRANT ALL ON SCHEMA public TO CURRENT_USER` and `GRANT ALL ON SCHEMA public TO PUBLIC`, then exits 0 and logs that the schema was wiped. A services test with a mocked connection asserts these four statements run in this order and the transaction commits.
- [ ] Without `--yes`, `nuke` exits non-zero, creates no engine, runs no SQL and logs one error telling the user to pass `--yes`.
- [ ] When connecting or any statement raises a `SQLAlchemyError`, `nuke` exits non-zero, rolls back and logs one error naming the exception class and the step, like `push`. A test asserts that the database URL, user, password and host never appear in the log records, stdout or stderr.
- [ ] `pnpm --filter @lang3s/frontend auth:nuke --yes` deletes the file at `AUTH_DATABASE_URL` and its `-wal` and `-shm` files, and exits 0 when some or all of them are already missing. Without `--yes` it deletes nothing and exits non-zero. A frontend test covers both cases in a temporary directory.
- [ ] A root `pnpm db:nuke` script runs the backend `nuke` and then `auth:nuke`, passing `--yes` through to both, and a repo test asserts the root `package.json` defines it that way.
- [ ] `push`, `seed-ontology`, `db:push`, `db:seed` and `db:update` behave as before, and their tests still pass.

## Out of scope
- Re-creating the schema or running migrations after the wipe (run `pnpm db:push` afterwards).
- Dropping schemas other than `public`, or dropping the database itself.
- Interactive confirmation prompts.
- Guarding against production databases beyond the `--yes` flag.
- Changing the README or any model.
