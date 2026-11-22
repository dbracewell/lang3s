status: approved
approved_by: David Bracewell
approved_hash: de8862c55ada150af27213eace368205384c5234c53008eb48582c8ef0bf6f30

# 008-db-push One command builds both databases from the current models
Depends on: 006-unified-env-file

## User story

As a Lang3s developer, I want `pnpm db:push` to create the backend's Postgres schema, including its extensions and partitions, and the frontend's better-auth tables, so that I can start from an empty database with one command.

## Acceptance criteria

- [ ] Root `pnpm db:push` runs the backend's `db:push` script, then `pnpm --filter @lang3s/frontend auth:migrate`, and exits non-zero as soon as either fails. The backend script is `LANG3S_ENV_FILE=../.env uv run python -m lang3s.services.db push`.
- [ ] `push` runs `CREATE EXTENSION IF NOT EXISTS` for `vector`, `pgroonga` and `ltree` before creating any table. It then creates every table in `Base.metadata` that doesn't exist yet, with every domain's `models.py` imported, all in one transaction. A services test with a mocked connection asserts this order.
- [ ] After the tables, `push` creates `text_annotations_part_0` to `text_annotations_part_9` as hash partitions of `text_annotations` (`MODULUS 10`, `REMAINDER 0` to `9`) with `IF NOT EXISTS`. Running `push` twice raises no error.
- [ ] `create_hash_partitions(conn, table, modulus)` raises `ValueError`, before running any SQL, unless `table` is a table in `Base.metadata` declared with `postgresql_partition_by` and `modulus` is an `int` from 1 to 64. Table and partition names are quoted with the dialect's identifier preparer.
- [ ] If an extension can't be created, `push` exits non-zero, logs an error naming the extension, and rolls back so that no table is created. Neither the log nor the error output includes the database URL.
- [ ] `backend/README.md` documents `pnpm db:push`, the three extensions it needs (with a note that `pgroonga` must be installed on the server and usually needs a superuser), and that it is meant for new or development databases.

## Out of scope

- Alembic, migrations, and `pnpm db:update`.
- Loading the ontology files.
- Dropping or resetting existing tables.
- Changing any model, or Docker and production setup.
