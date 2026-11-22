status: approved
approved_by: David Bracewell
approved_hash: 11963297f9a3170b364fa68a7851433a14c5ecd6077194a19370690c3a414e4f

# 014-db-cli-real-connect-failure-test A real refused connection is reported without the database URL
Depends on: 013-db-cli-connection-failure-redaction

## User story
As a Lang3s developer, I want a test that runs the database command against a real refused connection, so that a change in how SQLAlchemy or psycopg wraps connection errors can't start leaking `DATABASE_URL` without a failing test.

## Acceptance criteria
- [ ] A services test runs `push` and `seed-ontology` through `lang3s.services.db.main` with SQLAlchemy's own `create_engine` and a `postgresql+psycopg://` URL whose host is `127.0.0.1`, whose port is `1` and whose user and password are unique test strings. Both commands exit non-zero within 10 seconds.
- [ ] Each command logs exactly one error, which names the step `connect` and the exception class `OperationalError`.
- [ ] The URL, user and password never appear in the log records (including formatted tracebacks), stdout or stderr.
- [ ] A test runs `python -m lang3s.services.db push` in a subprocess with `DATABASE_URL` set to the same kind of URL, and asserts a non-zero exit, no `Traceback` in stderr, and that neither stdout nor stderr contains the URL, user or password.
- [ ] The tests need no running Postgres server and no network access beyond the loopback interface.

## Out of scope
- Changing the production code in `lang3s.services.db` or `lang3s.core.logger`.
- Testing against a running Postgres server.
- Retrying failed connections.
