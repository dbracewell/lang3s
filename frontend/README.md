# Lang3s frontend

The web app for Lang3s. It's where people browse documents and their extractions, slice and dice the results, manage the ontology and metadata the NLP pipeline uses, and, eventually, chat with their extractions.

It's built with SvelteKit (Svelte 5 runes, with experimental async and remote functions), Tailwind CSS 4, and shadcn-svelte. better-auth handles accounts, and TanStack Query calls the backend through a client generated from its OpenAPI schema.

## Requirements

- Node.js and pnpm (the version is pinned in the root `package.json`)
- The backend API running for anything beyond the sign-in pages (see [../backend/README.md](../backend/README.md))

## Setup

Run these from the repo root. The frontend and backend share one `.env` there in development (`vite.config.ts` sets SvelteKit's `env.dir` to the repo root):

```bash
pnpm install
cp .env.example .env                          # then fill in the values below
pnpm --filter @lang3s/frontend auth:migrate   # create the better-auth tables in SQLite
pnpm --filter @lang3s/frontend dev            # http://localhost:5173
```

`pnpm dev` at the repo root starts the frontend and backend together. On first run, open `/install` and enter `ADMIN_PASSPHRASE` to create the initial admin account. The page redirects away once any user exists.

## Configuration

The variables are declared in [`src/env.ts`](src/env.ts):

| Variable             | Purpose                                                                                                                                                                                                                                                                                                                                                                                        |
| -------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `AUTH_DATABASE_URL`  | SQLite file for better-auth (for example `local.db`). It's named apart from the backend's Postgres `DATABASE_URL` so a shell export can't feed one app's database to the other.                                                                                                                                                                                                                |
| `ORIGIN`             | The app's public base URL                                                                                                                                                                                                                                                                                                                                                                      |
| `BETTER_AUTH_SECRET` | Token signing secret. Use 32+ high-entropy characters in production                                                                                                                                                                                                                                                                                                                            |
| `ADMIN_PASSPHRASE`   | Unlocks `/install`                                                                                                                                                                                                                                                                                                                                                                             |
| `SYSTEM_KEY`         | Sent by the backend in the `x-lang3s-system-key` header. Authorizes system publishers on `/api/stream`, and lets `/api/verify` trust the caller's IP in `x-lang3s-client-ip`, so its 100-per-minute limit counts each client. Must equal the backend's `SYSTEM_KEY`. When empty or unset, publishers are rejected and `/api/verify` ignores that header, limiting by the backend's own address |
| `ADDRESS_HEADER`     | Client IP header set by a trusted reverse proxy (for example `x-real-ip`). Must match adapter-node's `ADDRESS_HEADER`; better-auth trusts no IP header when it's unset                                                                                                                                                                                                                         |
| `PUBLIC_BACKEND_URL` | Base URL of the backend API, exposed to the browser                                                                                                                                                                                                                                                                                                                                            |

## How it fits together

- **Auth:** better-auth (`src/lib/server/auth.ts`) stores users, roles, and sessions in SQLite. It issues JWTs through its `jwt` plugin and serves them at `/api/auth/jwks`, where the backend verifies them. It also accepts API keys in the `lang3s-api-key` header. Role permissions live in `src/lib/server/role-permissions.ts` and `src/lib/features/auth/permissions.ts`.
- **Backend calls:** `src/lib/api.ts` configures the generated client in `src/lib/clients/core/` and attaches the user's JWT to every request.
- **Live events:** `/api/stream` is a server-sent events endpoint. Signed-in browsers subscribe with `GET`. Backend jobs publish with `POST` and the `x-lang3s-system-key` header, which must equal `SYSTEM_KEY`. A shared worker (`src/lib/workers/`) keeps one connection per browser.

## Project layout

```
src/
  routes/
    (public)/auth, install       sign-in and first-run setup
    (main)/documents             document list and document view
    (main)/system/ontology       ontology viewer and editor
    (main)/system/metadata       metadata fields
    (main)/admin, profile        user management and the current user
    api/stream                   server-sent events
  lib/
    features/<name>/             feature code: components/, schemas.ts (zod), *.remote.ts, index.ts
    components/                  app-level components (navbar, pagination, dialogs)
    components/ui/               shadcn-svelte primitives (generated, don't hand-edit)
    clients/core/                generated API client (don't hand-edit)
    server/                      server-only code: auth, navigation, permissions
```

Imports use the `#lib/...` alias and include the file extension, for example `import { x } from "#lib/features/auth/schemas.ts"`.

## Regenerating the API client

When the backend API changes, start the backend and run:

```bash
pnpm --filter @lang3s/frontend codegen
```

This reads `http://localhost:23000/api/py/openapi.json` (configured in `openapi-ts.config.ts`) and rewrites `src/lib/clients/core/`. Commit the result.

## Development

| Task                     | Command                                             |
| ------------------------ | --------------------------------------------------- |
| Unit and component tests | `pnpm test:unit` (Vitest; add `--run` for one pass) |
| All tests                | `pnpm test` (Vitest, then Playwright)               |
| Lint and format check    | `pnpm lint` (Prettier and ESLint)                   |
| Format                   | `pnpm format`                                       |
| Type check               | `pnpm check` (svelte-check)                         |
| Import boundaries        | `pnpm check-deps` (dependency-cruiser)              |
| Mutation testing         | `pnpm test:mutation` (Stryker)                      |
| Production build         | `pnpm build`, then `pnpm preview`                   |

Run these from this folder, or from the root with `pnpm --filter @lang3s/frontend <script>`.

- **Tests sit next to the code they cover:** `*.test.ts` runs in Node, `*.svelte.test.ts` runs in a headless Chromium browser, and `*.e2e.ts` runs under Playwright against a production build.
- **Import boundaries** are defined in [`.dependency-cruiser.cjs`](.dependency-cruiser.cjs):
    - Client code can't import `src/lib/server`.
    - `src/lib` can't import routes.
    - A feature can only import itself, `common`, and `auth`.
    - UI primitives stay generic.
    - Every imported package must be declared.
- **Mutation testing** (`stryker.config.mjs`) breaks below a 70% score. The story workflow runs it only on changed files, through `scripts/mutate.sh`.
- **Agent skills** for Svelte, shadcn-svelte, and better-auth are in `.agents/skills/`.

## License

GPL-3.0-or-later. See [LICENSE](../LICENSE).
