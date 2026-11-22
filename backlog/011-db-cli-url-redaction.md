status: approved
approved_by: David Bracewell
approved_hash: 258d1603a55b16ef0f0d0b1297038fe1144ad4f857a3adbcf82f198d18ec7129

# 011-db-cli-url-redaction The database command never prints the database URL
Depends on: 008-db-push

## User story

As a Lang3s developer, I want every failure of `python -m lang3s.services.db` to report what went wrong without printing `DATABASE_URL` or its credentials, so that terminal output and CI logs never leak database passwords.

## Acceptance criteria

- [ ] When `create_engine` raises `sqlalchemy.exc.ArgumentError` for a malformed `DATABASE_URL`, the command exits non-zero and logs one error saying the database URL is invalid. A services test sets a malformed URL containing a password and asserts that neither the log records nor stderr nor stdout contain the URL, the password or the host.
- [ ] When any `SQLAlchemyError` is raised after the extensions are created (during table or partition creation), the command exits non-zero, the transaction rolls back, and it logs one error naming the exception class and the step that failed (`tables` or `partitions`). A services test whose driver error message embeds the full URL asserts that the URL, password, user and host never appear in the log records, stderr or stdout.
- [ ] `RedactTransportTokens` in `lang3s.core.logger` also replaces the password in any `postgresql://` or `postgresql+driver://` URL in a log message or its arguments with `[redacted]`. A core test covers a URL with a password, a URL without one, and a message with no URL, which is left unchanged.
- [ ] The existing extension-failure behavior from 008-db-push is unchanged, and its tests still pass.

## Out of scope

- Redacting database URLs in the FastAPI app's error responses or request logs.
- Supporting the `postgres://` URL scheme.
- Changing `pnpm db:push`, the README, or any model.
