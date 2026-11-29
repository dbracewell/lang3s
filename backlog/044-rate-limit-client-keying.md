status: approved
approved_by: David Bracewell
approved_hash: cb8ad121d59254eb883e9db69fef698a83b692c63f369c9524fd7233a643b9f3

# 044-rate-limit-client-keying Rate limits key on the real client, not the backend or a proxy

Depends on: 025-auth-rate-limits

## User story

As a Lang3s operator, I want rate limits to count each real client separately, so that one client sending bad API keys through the backend can't lock every API-key user out, and a reverse proxy doesn't make all users share one limit.

## Acceptance criteria

- [ ] When the backend verifies an API key, it sends the system key in `x-lang3s-system-key` and the caller's client IP in `x-lang3s-client-ip` to `/api/verify`. A services test checks both headers and that the key is still never logged.
- [ ] `/api/verify` applies its 100-per-minute limit to `x-lang3s-client-ip` only when `x-lang3s-system-key` matches `SYSTEM_KEY` (constant-time comparison). A frontend test shows 100 refused requests for client A through the backend leave client B unaffected.
- [ ] Without a matching system key, `x-lang3s-client-ip` is ignored and the limit keys on `getClientAddress()`. A test with a spoofed header and no system key, or a wrong one, is still limited per connection address.
- [ ] better-auth's own client IP detection (`advanced.ipAddress`) uses the same trusted proxy header as SvelteKit's `getClientAddress()`, and doesn't trust a raw `x-forwarded-for` by default. A frontend test checks the auth options.
- [ ] `.env.example` documents the proxy settings (`ADDRESS_HEADER`, `XFF_DEPTH`) that client IP detection depends on, and repo tests check the entries exist.

## Out of scope

- Shared rate-limit storage across several frontend instances.
- Changing the limits themselves (5 per minute for login and install, 100 per minute for `/api/verify`).
