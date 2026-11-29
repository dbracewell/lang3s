status: approved
approved_by: David Bracewell
approved_hash: 8c39cb9cd68ae3b396b2a93477f4e6c644d7fc55afa5bf8478a0357e84f4c2aa

# 013-db-cli-connection-failure-redaction The database command reports connection, seed, stamp and commit failures without the database URL
Depends on: 011-db-cli-url-redaction

## User story
As a Lang3s developer, I want `python -m lang3s.services.db` to report connection, ontology seeding, Alembic stamping and commit failures as one short error without a traceback, so that a wrong password or unreachable host never prints `DATABASE_URL`, its user, password or host to the terminal or CI logs.

## Acceptance criteria
- [ ] When opening the connection raises any `SQLAlchemyError` (for example `OperationalError` for a refused connection or a rejected password), `push` and `seed-ontology` exit non-zero and log one error naming the exception class and the step `connect`. A services test whose driver error message embeds the full URL asserts that the URL, user, password and host never appear in the log records, stderr or stdout.
- [ ] When `seed_ontology` raises a `SQLAlchemyError` that is not an `OntologySeedError`, `push` and `seed-ontology` exit non-zero, the transaction rolls back, and the command logs one error naming the exception class and the step `ontology`, with the same leak assertions.
- [ ] When `stamp_head` or the final commit raises a `SQLAlchemyError`, `push` exits non-zero and logs one error naming the exception class and the step (`stamp` or `commit`), with the same leak assertions.
- [ ] When `logger.exception` or `exc_info=True` is used, `RedactTransportTokens` also redacts Postgres URL passwords in the formatted traceback text. A core test logs an exception whose message contains `postgresql://user:secret@host/db` with `exc_info` and asserts the handler output contains `[redacted]` and not `secret`.
- [ ] The behavior from 008-db-push and 011-db-cli-url-redaction is unchanged, and their tests still pass.

## Out of scope
- Redacting database URLs in the FastAPI app's error responses or request logs.
- Supporting the `postgres://` URL scheme.
- Retrying failed connections.
- Changing `pnpm db:push`, the README, or any model.
