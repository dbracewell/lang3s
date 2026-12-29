status: approved
approved_by: David Bracewell
approved_hash: 2a8ad5a6f142e6c750b363d0c9921c5794d6d4b6a505793c18be2346bb91c016

# 187-compose-stack Run all of Lang3s with Docker Compose
Depends on: 181-multi-host-auth, 182-optional-llm, 183-backend-image, 184-frontend-image, 185-postgres-image, 186-models-image, 195-requeue-on-worker-stop

## User story
As an operator, I want one Compose file that runs the whole app so that I can start Lang3s without a source checkout.

## Context
The annotation worker exits with code 0 when its models fail to load, so a restart policy of `on-failure` would not restart it. An empty `AGENT_API_KEY` or `SYSTEM_KEY` in the environment wins over the secret file, so leave them out.

## Acceptance criteria
- [ ] With the secret files in place, `docker compose up --wait` on a clean machine starts every service, and the first page is the admin setup page.
- [ ] After creating the admin, a user can upload a document, see it annotated, find it by search and receive live job updates.
- [ ] The API and annotation worker start only after the migrate and models steps succeed. If either fails, they do not start, and `docker compose ps -a` shows which step failed.
- [ ] Only the proxy publishes ports. Postgres, Redis, the API and the frontend cannot be reached directly from another machine.
- [ ] The app works over HTTP on localhost and on the machine's LAN address. With a domain set, that domain uses HTTPS with an automatic certificate and redirects HTTP to HTTPS.
- [ ] Sign-in and `/api/verify` rate limits use the real client address. A client that sends its own forwarding headers does not change it.
- [ ] Every secret comes from a file under `/run/secrets`, and none appears in `docker compose config` or `docker inspect`.
- [ ] After `docker compose down` and `up`, users, documents, analytics, topics and queued jobs are still there.
- [ ] A separate Compose file builds the images from a source checkout. Another runs only Postgres and Redis on localhost, for use with `pnpm dev`.

## Out of scope
- Generating secrets (191-install-script).
- Using an existing external Postgres or Redis.
