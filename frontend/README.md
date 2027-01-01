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

| Variable             | Purpose                                                                                                                                                                                                                                                                                                      |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `AUTH_DATABASE_URL`  | SQLite file for better-auth (for example `local.db`). It's named apart from the backend's Postgres `DATABASE_URL` so a shell export can't feed one app's database to the other.                                                                                                                              |
| `ORIGIN`             | The app's public base URL. Required unless `ALLOWED_ORIGINS` is set                                                                                                                                                                                                                                          |
| `ALLOWED_ORIGINS`    | Comma-separated origins the app is reached at behind a proxy. Replaces `ORIGIN`; see [Several addresses](#several-addresses)                                                                                                                                                                                 |
| `PROTOCOL_HEADER`    | Header the proxy sets to the request's scheme. Required in production with `ALLOWED_ORIGINS`                                                                                                                                                                                                                 |
| `JWT_ISSUER`         | Issuer and audience of the JWTs. Must equal the backend's `JWT_ISSUER`. When empty or unset, it is the first allowed origin, or else `ORIGIN`                                                                                                                                                                |
| `BETTER_AUTH_SECRET` | Token signing secret. Use 32+ high-entropy characters in production. Required in production, optional in development                                                                                                                                                                                         |
| `ADMIN_PASSPHRASE`   | Unlocks `/install`. Optional: without it, `/install` stays locked                                                                                                                                                                                                                                            |
| `SYSTEM_KEY`         | Sent by the backend in the `x-lang3s-system-key` header so `/api/verify` trusts the caller's IP in `x-lang3s-client-ip`, counting its 100-per-minute limit per client. Must equal the backend's `SYSTEM_KEY`. When empty or unset, `/api/verify` ignores that header and limits by the backend's own address |
| `REDIS_HOST`         | Hostname or IP address of the Redis server used for event pub/sub. Matches the backend's `REDIS_HOST` (defaults to `localhost`)                                                                                                                                                                              |
| `EVENTS_CHANNEL`     | Redis pub/sub channel for backend-to-frontend live events. Matches the backend's `EVENTS_CHANNEL` (defaults to `lang3s-events`)                                                                                                                                                                              |
| `ADDRESS_HEADER`     | Client IP header set by a trusted reverse proxy (for example `x-real-ip`). Must match adapter-node's `ADDRESS_HEADER`; better-auth trusts no IP header when it's unset                                                                                                                                       |
| `PUBLIC_BACKEND_URL` | Base URL of the backend API, exposed to the browser. A path such as `/api/py` works when a proxy serves the API on the app's own origins                                                                                                                                                                     |

`AUTH_DATABASE_URL`, `PUBLIC_BACKEND_URL` and either `ORIGIN` or `ALLOWED_ORIGINS` are required to run the app. When `BETTER_AUTH_SECRET`, `ADMIN_PASSPHRASE` or `SYSTEM_KEY` is empty or unset, it is read from the file of that name in `/run/secrets`.

## Running in production

```bash
pnpm --filter @lang3s/frontend build   # needs no settings or secrets
cd frontend && node build              # listens on HOST:PORT, by default 0.0.0.0:3000
```

`node build` needs `build/`, `package.json` and the production dependencies. It takes its settings from the environment and `/run/secrets`, and does not read `.env`.

Add packages the app imports to `devDependencies`: the build bundles those, so production doesn't install them or their peers, such as Vite. Only native packages, such as `better-sqlite3`, can't be bundled and belong in `dependencies`.

Before it accepts requests, the server creates or migrates the auth database, and exits with an error if it can't. On `SIGTERM` it ends open `/api/stream` connections and exits within 10 seconds.

### Docker image

Build it from the repo root:

```bash
docker build -f docker/frontend/Dockerfile -t lang3s-frontend .
```

Run it with the [settings](#configuration) in `lang3s.env`:

```bash
docker run --env-file lang3s.env -v lang3s-auth:/data -p 3000:3000 lang3s-frontend
```

- **Settings:** they are read when the container starts, so one image fits every install. The secrets can be files in `/run/secrets` instead.
- **Storage:** mount a volume at `/data`. It holds the auth database (`AUTH_DATABASE_URL` is already set to `/data/auth.db`), so accounts survive when the container is replaced. The server runs as user `1000`, which must be able to write to it. It writes nowhere else, so the container also runs with `--read-only`.
- **Health check:** the container is healthy once the home page responds with a success or a redirect (status 200-399), with or without an admin account.

### Several addresses

Behind a reverse proxy, one install can be reached at several addresses, for example on this machine, on the network and on a domain:

```bash
ALLOWED_ORIGINS=http://localhost,http://192.168.1.20,https://lang3s.example.com
PROTOCOL_HEADER=x-forwarded-proto
JWT_ISSUER=https://lang3s.example.com   # the same value for the backend
PUBLIC_BACKEND_URL=/api/py              # the proxy serves the API at this path
```

- Leave `ORIGIN` unset, not empty. The server does not start with both, or with `ALLOWED_ORIGINS` but no `PROTOCOL_HEADER`.
- The app trusts the protocol and host headers. The proxy must overwrite any value the client sent, not pass it through, and the app must be reachable only through the proxy.
- The public host comes from the `Host` header. If the proxy changes it, set `HOST_HEADER` to the header that carries the original host.
- Requests other than `GET`, `HEAD` and `OPTIONS` get a 403 at an origin that is not listed.
- Each address has its own session. Its cookie is `Secure` only on HTTPS.
- Set the same `JWT_ISSUER` for both apps. The backend needs it whenever its `AUTH_URL` is not the first origin, because it otherwise expects `AUTH_URL` as the issuer.

## How it fits together

- **Auth:** better-auth (`src/lib/server/auth.ts`) stores users, roles, and sessions in SQLite. It issues JWTs through its `jwt` plugin and serves them at `/api/auth/jwks`, where the backend verifies them. It also accepts API keys in the `lang3s-api-key` header. Role permissions live in `src/lib/server/role-permissions.ts` and `src/lib/features/auth/permissions.ts`.
- **Backend calls:** `src/lib/api.ts` configures the generated client in `src/lib/clients/core/` and attaches the user's JWT to every request.
- **Live events:** `/api/stream` is a server-sent events endpoint. Signed-in browsers subscribe with `GET`. The SvelteKit server subscribes to the backend's Redis pub/sub channel (`EVENTS_CHANNEL` on `REDIS_HOST`) and fans out validated events to connected users. A shared worker (`src/lib/workers/`) keeps one connection per browser.

## Project layout

```
src/
  routes/
    (public)/auth, install       sign-in and first-run setup
    (main)/documents             document list and document view
    (main)/search                search of documents, sentences, topics and KB entities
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
| Production build         | `pnpm build`, then `node build`                     |

Run these from this folder, or from the root with `pnpm --filter @lang3s/frontend <script>`.

- **Tests sit next to the code they cover:** `*.test.ts` runs in Node, `*.svelte.test.ts` runs in a headless Chromium browser, and `*.e2e.ts` runs under Playwright. `src/node-server.e2e.ts` builds the app and starts the production server itself.
- **Import boundaries** are defined in [`.dependency-cruiser.cjs`](.dependency-cruiser.cjs):
    - Client code can't import `src/lib/server`.
    - `src/lib` can't import routes.
    - A feature can only import itself, `common`, and `auth`.
    - UI primitives stay generic.
    - Every imported package must be declared.
- **Mutation testing** (`stryker.config.mjs`) breaks below a 70% score. The story workflow runs it only on changed files, through `scripts/mutate.sh`.
- **Agent skills** for Svelte, shadcn-svelte, and better-auth are in `.agents/skills/`.

## License

AGPL-3.0-or-later. See [LICENSE](../LICENSE).
