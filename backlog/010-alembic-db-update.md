status: approved
approved_by: David Bracewell
approved_hash: 4d6444f3161b1f6cb9382329fb23c64d226f2da798517908d2b5a3e39cd01bd3

# 010-alembic-db-update pnpm db:update migrates both databases
Depends on: 008-db-push

## User story

As a Lang3s developer, I want `pnpm db:update` to apply pending schema migrations to both the backend and the frontend databases, and `pnpm db:revision` to generate a backend migration from model changes, so that existing databases keep up with the code without being rebuilt.

## Acceptance criteria

- [ ] Alembic is configured in `backend/packages/services` (`alembic.ini` and a `migrations/` folder). `env.py` gets its URL from `config.require_database_url()`, uses the async driver, and sets `target_metadata` to `Base.metadata` with every domain's `models.py` imported.
- [ ] A baseline revision creates the extensions, tables and partitions by calling the same functions as `push`, so `alembic upgrade head` on an empty database produces the same schema as `db:push`. A services test asserts the baseline calls those functions.
- [ ] At the end of a successful `push`, the database is stamped at Alembic `head`, so running `db:update` straight after `db:push` applies nothing.
- [ ] Root `pnpm db:update` runs the backend's `alembic upgrade head` (with `LANG3S_ENV_FILE=../.env`), then `pnpm --filter @lang3s/frontend auth:migrate`, and exits non-zero as soon as either fails.
- [ ] `pnpm db:revision -m "message"` runs `alembic revision --autogenerate`. Autogenerate ignores the `text_annotations_part_N` partitions and extension-owned objects, so a revision generated straight after `db:push` contains no operations.
- [ ] `backend/README.md` documents `db:push` versus `db:update`, and how to write and review a migration with `db:revision`.

## Out of scope

- Downgrade testing beyond the baseline.
- Running migrations automatically when the app starts.
- Changing the frontend's better-auth schema or adapter.
- Docker and production deployment.
