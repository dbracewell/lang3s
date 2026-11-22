status: approved
approved_by: David Bracewell
approved_hash: 83ffc5fdd027cfa888d548b5058891fcd2f0681cf52859e3c19c0415dbb76003

# 006-unified-env-file Frontend and backend share one repo-root .env in development
Depends on: 003-frontend-env-example, 004-stream-system-key

## User story

As a Lang3s developer, I want one `.env` at the repo root that both apps read during development, so that shared values like `SYSTEM_KEY` can't drift apart, while production containers read only their real environment and `/run/secrets`.

## Acceptance criteria

- [ ] A root `.env.example` replaces `frontend/.env.example` and `backend/.env.example`, which are deleted. It has one assignment, each preceded by a `#` comment, for each `frontend/src/env.ts` variable and for `DATABASE_URL`, `AUTH_URL`, and `CORS_ALLOWED_ORIGINS`, plus a commented-out `# ROOT_DIR=` line. `SYSTEM_KEY=""` appears once, with a comment saying both apps read it. The checks from stories 003 and 004 now read the root file.
- [ ] `vite.config.ts` sets SvelteKit's `env.dir` to the repo root, so `vite dev` loads the root `.env`. No variable in `env.ts` sets `static: true`.
- [ ] When `LANG3S_ENV_FILE` names a file, `Config()` loads settings from it. A real environment variable overrides the same name in the file, and a `/run/secrets` value is used only when neither sets the name.
- [ ] When `LANG3S_ENV_FILE` is unset, `Config()` reads no dotenv file, even if `.env` exists in the working directory. When it names a missing file, `Config()` raises `ConfigValidationError` naming the path.
- [ ] `pnpm dev` and `pnpm --filter @lang3s/backend dev` start the backend with `LANG3S_ENV_FILE` pointing at the root `.env`. `backend/README.md` and `frontend/README.md` say to run `cp .env.example .env` at the repo root.
- [ ] A root `.dockerignore` excludes `.env` and `**/.env`. `.gitignore` no longer special-cases `frontend/.env.example`, and `pnpm test` passes in CI.

## Out of scope

- Dockerfiles, compose files, or other production build files.
- Reading `/run/secrets` in the frontend.
- Merging or renaming `ORIGIN`, `AUTH_URL`, and `CORS_ALLOWED_ORIGINS`.
- Adding, removing, or changing variables in `frontend/src/env.ts` or `Config`.
- Moving developers' existing `frontend/.env` and `backend/.env` files.
