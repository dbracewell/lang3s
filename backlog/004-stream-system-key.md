status: approved
approved_by: David Bracewell
approved_hash: 68fbbdd61bb4890881b8247d111afd71a7c7d3e698aab3fcc5e8538c96dab7c9

# 004-stream-system-key System publishers authenticate to /api/stream with SYSTEM_KEY, not ADMIN_PASSPHRASE
Depends on: 003-frontend-env-example

## User story

As a Lang3s operator, I want backend jobs to publish live events with the backend's existing `SYSTEM_KEY` instead of the admin install passphrase, so that one secret no longer both unlocks `/install` and authorizes system-wide events, and each can be rotated alone.

## Acceptance criteria

- [ ] `POST /api/stream` (`frontend/src/routes/api/stream/+server.ts`) with no signed-in user and an `x-lang3s-system-key` header equal to the frontend's `SYSTEM_KEY` accepts a valid event as a system publisher, keeping the event's own `userId`. The same request with the header equal to `ADMIN_PASSPHRASE` (set to a different value) returns 401.
- [ ] When `SYSTEM_KEY` is empty, an anonymous `POST /api/stream` returns 401 whatever the header holds, including an empty header.
- [ ] `frontend/src/env.ts` declares a private `SYSTEM_KEY` whose description says it must equal the backend's `SYSTEM_KEY`. `frontend/.env.example` has `SYSTEM_KEY=""` with a comment saying the same and to generate it with `openssl rand -hex 32`. `ADMIN_PASSPHRASE`'s description and comment mention only `/install`. The `frontend/README.md` configuration table matches.
- [ ] The backend's `GET /ontology/stream` route sends `config.system_key` as the `x-lang3s-system-key` header instead of the hard-coded `"changeme"`. A services test with a mocked `httpx.AsyncClient` asserts the header value.
- [ ] `backend/.env.example` documents `SYSTEM_KEY` as a commented-out line that says it must match the frontend's `SYSTEM_KEY`. `mprocs.yaml` lists `SYSTEM_KEY: null` under the frontend's `env`.
- [ ] The CI workflow's throwaway-values step also generates and masks a random `SYSTEM_KEY`, and `pnpm test` passes in CI.

## Out of scope

- The `/install` flow and how `ADMIN_PASSPHRASE` is checked there.
- The hard-coded `http://localhost:5173` URL in the ontology stream route.
- `SYSTEM_USER`'s use of `config.system_key` in `services/common/security.py`.
- Rate limiting, CORS, and event schemas on `/api/stream`.
